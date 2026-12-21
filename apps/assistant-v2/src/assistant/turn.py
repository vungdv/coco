"""One LLM turn: one message in, one tool call out."""

from datetime import date

from pydantic_ai import Agent, ToolOutput
from pydantic_ai.models import Model

from assistant.prompt import system_prompt, user_prompt
from assistant.tools import ignore_message, record_order


def run_turn(model: Model, text: str, today: date) -> None:
    # As output functions, the tools end the run: the model is asked once and never sees a tool's result.
    # Named explicitly, because the prompt uses these names and the library would add a prefix.
    tools = [ToolOutput(record_order, name="record_order"), ToolOutput(ignore_message, name="ignore_message")]
    agent = Agent(model, name="order_assistant", output_type=tools, instructions=system_prompt(today), retries=0)
    agent.run_sync(user_prompt(text), model_settings={"temperature": 0})
