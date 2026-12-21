"""One LLM turn: one event in, one decision out."""

from opentelemetry import context
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from pydantic_ai import Agent, NativeOutput, ToolOutput
from pydantic_ai.models import Model
from pydantic_ai.output import OutputSpec

from assistant import prompt, voice_prompt
from assistant.event import CloudEvent
from assistant.tools import ignore_message, record_order, voice_answer


def question(event: CloudEvent) -> tuple[str, str, OutputSpec[None]]:
    """What the model is asked about an event: its instructions, the user message and the form of the answer. Each type
    of event has its own. Raises ValueError for an event the agent cannot read."""
    match event.type:
        case prompt.MESSAGE_V1:
            tools = [ToolOutput(record_order, name="record_order"), ToolOutput(ignore_message, name="ignore_message")]
            return prompt.system_prompt(event), prompt.user_prompt(event), tools
        case voice_prompt.COMMAND_V1:
            return voice_prompt.SYSTEM_PROMPT, voice_prompt.user_prompt(event), NativeOutput(voice_answer)
        case _:
            raise ValueError(f"the agent does not read {event.type} events")


def run_turn(model: Model, event: CloudEvent) -> None:
    instructions, user_message, answer = question(event)

    # The agent is the LLM with its prompts and the form of its answer. It runs one turn for one event.
    agent = Agent(model, name="order_assistant", output_type=answer, instructions=instructions, retries=0)

    # The run joins the event's trace, which started where the event was made.
    carrier = {"traceparent": event.traceparent} if event.traceparent else {}
    token = context.attach(TraceContextTextMapPropagator().extract(carrier))
    try:
        agent.run_sync(user_message, model_settings={"temperature": 0})
    finally:
        context.detach(token)
