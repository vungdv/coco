"""One LLM turn: one event in, one tool call out."""

from opentelemetry import context
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from pydantic_ai import Agent, ToolOutput
from pydantic_ai.models import Model

from assistant.event import CloudEvent
from assistant.prompt import system_prompt, user_prompt
from assistant.tools import ignore_message, record_order


def run_turn(model: Model, event: CloudEvent) -> None:

    # Prompts & user message for the event.
    instruction = system_prompt(event)
    user_message = user_prompt(event)

    # Tools used by the agent to process the event.
    tools = [ToolOutput(record_order, name="record_order"), ToolOutput(ignore_message, name="ignore_message")]

    # The agent is the LLM with its prompts and tools. It runs one turn for one event.
    agent = Agent(model, name="order_assistant", output_type=tools, instructions=instruction, retries=0)

    # The run joins the event's trace, which started where the message was read.
    carrier = {"traceparent": event.traceparent} if event.traceparent else {}
    token = context.attach(TraceContextTextMapPropagator().extract(carrier))
    try:
        agent.run_sync(user_message, model_settings={"temperature": 0})
    finally:
        context.detach(token)
