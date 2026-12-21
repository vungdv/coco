"""Command line: `uv run assistant "mai cho chị 2 phần"`."""

import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider

from assistant.telemetry import telemetry
from assistant.turn import run_turn


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit('usage: assistant "<message>"')
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    model = OpenAIChatModel(
        os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"), provider=OllamaProvider(base_url=f"{url}/v1")
    )
    user_message = sys.argv[1]

    with telemetry():
        run_turn(model, user_message, datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date())
