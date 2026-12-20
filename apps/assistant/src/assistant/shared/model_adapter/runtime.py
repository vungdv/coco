"""The agent: one `ModelRequest` to the model, asked once, with limits (ADR-0019 rules 5 and 8, step 3; ADR-0034).

Pydantic AI runs the call. For each call:
- one request: `UsageLimits(request_limit=1)`, no output retries (`retries=0`), and no retries in the provider's SDK
  (`max_retries=0`); the caller's retry policy decides what happens next, as before;
- no tools: the agent has none, and `tool_calls_limit=0`;
- the use's timeout, or less when the caller has less time left (a voice command's deadline);
- temperature 0, and the answer as a JSON object when the request has an `output_format`. The provider is told only
  "a JSON object" (`PromptedOutput`, with no schema text added: the prompt already describes the answer), or with
  `strict` the schema too (`NativeOutput`);
- an answer that is not a JSON object is a `ModelInvalid` error, never asked again. What the object says is checked
  by the use's code.

Spans: the OpenTelemetry GenAI spans of Pydantic AI, without prompts, answers or instructions (Q-SEC-4). They go to
the global tracer provider, which exports nothing until one is configured (TD-5).
"""

from __future__ import annotations

import logging
from typing import Any

from opentelemetry.trace import TracerProvider
from pydantic_ai import Agent, InstrumentationSettings, NativeOutput, PromptedOutput, StructuredDict, UsageLimits
from pydantic_ai import messages as wire
from pydantic_ai.capabilities import Instrumentation
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings as RunSettings

from assistant.contracts.model import Message, ModelInvalid, ModelRequest, ModelResponse
from assistant.shared.model_adapter.error_map import NOT_JSON, to_model_error
from assistant.shared.model_adapter.providers import build_model
from assistant.shared.model_adapter.settings import ModelSettings

log = logging.getLogger(__name__)

LIMITS = UsageLimits(request_limit=1, tool_calls_limit=0)


class ModelRuntime:
    """One use's model, built from its settings: the `AnswerModel` port."""

    def __init__(
        self,
        settings: ModelSettings,
        model: Model | None = None,
        *,
        tracer_provider: TracerProvider | None = None,
    ) -> None:
        self.settings = settings
        self.model = model if model is not None else build_model(settings)
        self._tracer_provider = tracer_provider

    def ask(self, request: ModelRequest, *, timeout: float | None = None) -> ModelResponse:
        """The one answer. Raises ModelUnavailable, ModelTimeout or ModelInvalid.

        `timeout` caps this call below the use's own timeout; None keeps the use's."""
        limit = self.settings.timeout if timeout is None else min(self.settings.timeout, timeout)
        run_settings: RunSettings = {"temperature": 0, "timeout": limit, "max_retries": 0}
        *earlier, last = request.input
        try:
            result = self._agent(request).run_sync(
                last.content,
                message_history=[_turn(m) for m in earlier],
                instructions=request.instructions,
                model_settings=run_settings,
                usage_limits=LIMITS,
            )
        except AgentRunError as e:
            raise to_model_error(e, self.settings.provider) from None  # the cause may hold the provider's text
        except (AttributeError, KeyError, IndexError, TypeError) as e:  # a response the runtime cannot read, e.g.
            # a null choice: no answer, as before. Logged, since a bug would look the same; the class only, as the
            # message may hold the answer
            log.error("model_response_unreadable intent=%s error=%s", request.name, type(e).__name__)
            raise ModelInvalid(NOT_JSON) from None
        written = result.response
        if request.output_format is not None:  # a whole object is a whole answer, whatever the provider says ended it
            return ModelResponse((Message("assistant", written.text or ""),), result.output)
        if written.finish_reason in ("length", "content_filter"):  # nothing in a plain text shows that it was cut off
            raise ModelInvalid("incomplete")
        return ModelResponse((Message("assistant", result.output),))

    def _agent(self, request: ModelRequest) -> Agent[None, Any]:
        output: Any = str
        if (fmt := request.output_format) is not None:
            answer = StructuredDict(dict(fmt.schema), name=request.name)  # any JSON object: the use checks the rest
            output = NativeOutput(answer, template=False) if fmt.strict else PromptedOutput(answer, template=False)
        spans = Instrumentation(
            settings=InstrumentationSettings(
                tracer_provider=self._tracer_provider, include_content=False, include_binary_content=False
            )
        )
        return Agent(self.model, output_type=output, name=request.name, retries=0, capabilities=[spans])

    def __repr__(self) -> str:  # the settings' repr hides the token
        return f"ModelRuntime({self.settings!r})"


def _turn(message: Message) -> wire.ModelMessage:
    if message.role == "user":
        return wire.ModelRequest(parts=[wire.UserPromptPart(message.content)])
    return wire.ModelResponse(parts=[wire.TextPart(message.content)])
