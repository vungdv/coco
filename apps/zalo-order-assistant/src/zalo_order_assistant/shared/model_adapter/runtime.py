"""The agent: one intent's question to the model, asked once, with limits (ADR-0019 rules 5 and 8, step 3).

Pydantic AI runs the call. For each call:
- one request: `UsageLimits(request_limit=1)`, no output retries (`retries=0`), and no retries in the provider's SDK
  (`max_retries=0`); the caller's retry policy decides what happens next, as before;
- no tools: the agent has none, and `tool_calls_limit=0`;
- the use's timeout, or less when the caller has less time left (a voice command's deadline);
- temperature 0, and the answer as a JSON object of the intent's answer type (`PromptedOutput` with the use's own
  prompt and no schema text added: the prompt already describes the answer);
- an answer that is not of that type is a failure (`ModelInvalid`), never asked again. What the answer means is
  checked by the use's code.

Spans: the OpenTelemetry GenAI spans of Pydantic AI, without prompts, answers or instructions (Q-SEC-4). They go to
the global tracer provider, which exports nothing until one is configured (TD-5).
"""

from __future__ import annotations

import logging
from typing import Any, Literal, cast

from opentelemetry.trace import TracerProvider
from pydantic import BaseModel
from pydantic_ai import Agent, InstrumentationSettings, NativeOutput, PromptedOutput, UsageLimits
from pydantic_ai.capabilities import Instrumentation
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings as RunSettings

from zalo_order_assistant.shared.model_adapter.errors import ModelInvalid
from zalo_order_assistant.shared.model_adapter.failures import NOT_JSON, to_failure
from zalo_order_assistant.shared.model_adapter.intent import Intent
from zalo_order_assistant.shared.model_adapter.providers import build_model
from zalo_order_assistant.shared.model_adapter.settings import ModelSettings

log = logging.getLogger(__name__)

Mode = Literal["prompted", "native"]
# Chosen by measurement (order-intake 2.design.md "Model runtime"); "native" asks the provider to hold the answer to
# the JSON schema instead. The accuracy runs may switch it to compare; the Assistant never does.
DEFAULT_MODE: Mode = "prompted"
LIMITS = UsageLimits(request_limit=1, tool_calls_limit=0)


class ModelRuntime:
    """One use's model, built from its settings. Replaces the `ChatModel` port of ADR-0018."""

    def __init__(
        self,
        settings: ModelSettings,
        model: Model | None = None,
        *,
        mode: Mode | None = None,
        tracer_provider: TracerProvider | None = None,
    ) -> None:
        self.settings = settings
        self.model = model if model is not None else build_model(settings)
        self.mode: Mode = mode or DEFAULT_MODE
        self._tracer_provider = tracer_provider
        self._agents: dict[str, Agent[None, Any]] = {}

    def ask[A: BaseModel](
        self, intent: Intent[A], instructions: str, prompt: str, *, timeout: float | None = None
    ) -> A:
        """The one answer, of the intent's type. Raises ModelUnavailable, ModelTimeout or ModelInvalid.

        `timeout` caps this call below the use's own timeout; None keeps the use's."""
        limit = self.settings.timeout if timeout is None else min(self.settings.timeout, timeout)
        run_settings: RunSettings = {"temperature": 0, "timeout": limit, "max_retries": 0}
        try:
            result = self._agent(intent).run_sync(
                prompt, instructions=instructions, model_settings=run_settings, usage_limits=LIMITS
            )
        except AgentRunError as e:
            raise to_failure(e, self.settings.provider) from None  # the cause may hold the provider's text
        except (AttributeError, KeyError, IndexError, TypeError) as e:  # a response the runtime cannot read, e.g.
            # a null choice: no answer, as before. Logged, since a bug would look the same; the class only, as the
            # message may hold the answer
            log.error("model_response_unreadable intent=%s error=%s", intent.name, type(e).__name__)
            raise ModelInvalid(NOT_JSON) from None
        return cast(A, result.output)

    def _agent(self, intent: Intent[Any]) -> Agent[None, Any]:
        agent = self._agents.get(intent.name)
        if agent is None:
            output: Any = (
                NativeOutput(intent.answer_type, template=False)
                if self.mode == "native"
                else PromptedOutput(intent.answer_type, template=False)
            )
            spans = Instrumentation(
                settings=InstrumentationSettings(
                    tracer_provider=self._tracer_provider, include_content=False, include_binary_content=False
                )
            )
            agent = Agent(self.model, output_type=output, name=intent.name, retries=0, capabilities=[spans])
            self._agents[intent.name] = agent
        return agent

    def __repr__(self) -> str:  # the settings' repr hides the token
        return f"ModelRuntime({self.settings!r}, mode={self.mode!r})"
