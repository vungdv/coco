"""One LLM turn: one event in, one decision out."""

from opentelemetry import context, trace
from opentelemetry.trace import StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from pydantic_ai import Agent, NativeOutput
from pydantic_ai.models import Model
from pydantic_ai.output import OutputSpec
from pydantic_ai.profiles import DEFAULT_PROMPTED_OUTPUT_TEMPLATE

from assistant import guard, prompt, voice_prompt
from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.scores import scored
from assistant.tools import ignore_message, record_order, voice_answer


def question(event: CloudEvent) -> tuple[str, str, OutputSpec[Decision]]:
    """What the model is asked about an event: its instructions, the user message and the form of the answer. Each type
    of event has its own. Raises ValueError for an event the agent cannot read."""
    match event.type:
        case prompt.ORDER_MESSAGE_V1:
            # Ollama holds the answer to the schema as it is written, so a reason or an op outside the lists cannot
            # come out. It does not show the model the schema: the template puts it in the instructions.
            answer: NativeOutput[Decision] = NativeOutput(
                [record_order, ignore_message], template=DEFAULT_PROMPTED_OUTPUT_TEMPLATE
            )
            return prompt.system_prompt(event), prompt.user_prompt(event), answer
        case voice_prompt.COMMAND_V1:
            return voice_prompt.SYSTEM_PROMPT, voice_prompt.user_prompt(event), NativeOutput(voice_answer)
        case _:
            raise ValueError(f"the agent does not read {event.type} events")


def run_turn(model: Model, event: CloudEvent) -> Decision:
    """Ask the model about one event, with the guard before and after it. Raises when the event cannot be read, or the
    model's answer cannot be used."""
    # The turn joins the event's trace, which started where the event was made, so its score is there too.
    carrier = {"traceparent": event.traceparent} if event.traceparent else {}
    token = context.attach(TraceContextTextMapPropagator().extract(carrier))
    try:
        decided = _decide(model, event)
    finally:
        context.detach(token)
    if isinstance(decided, Exception):
        raise decided
    return decided


@scored
def _decide(model: Model, event: CloudEvent) -> Decision | Exception:
    """The turn, in the span Pydantic Evals opens and scores. An error is returned, not raised: that span would record
    its message and chained stack trace, which can quote the words through a validation error (Q-SEC-4). So the error
    is recorded here with its type only, as Pydantic AI does for its own spans.

    A workaround, approved on 2026-12-22. Raise again, and drop this, once Pydantic Evals records only the type."""
    try:
        return _ask(model, event)
    except Exception as error:
        span = trace.get_current_span()
        span.add_event("exception", {"exception.type": f"{type(error).__module__}.{type(error).__qualname__}"})
        span.set_status(StatusCode.ERROR)
        return error


def _ask(model: Model, event: CloudEvent) -> Decision:
    instructions, user_message, answer = question(event)

    if blocked := guard.before(event):
        return blocked

    # The agent is the LLM with its prompts and the form of its answer. It runs one turn for one event.
    agent = Agent(model, name="order_assistant", output_type=answer, instructions=instructions, retries=0)
    return guard.after(event, agent.run_sync(user_message, model_settings={"temperature": 0}).output)
