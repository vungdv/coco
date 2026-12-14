"""The runtime's errors mapped to the three failure kinds, as before this step (spec zalo-intake 9.7-9.9).

| Runtime error | Ollama | Workers AI |
|---|---|---|
| HTTP status | 404 unavailable ("model missing"); 5xx timeout; other invalid | see below |
| Timeout before the request was sent (`connect`, `pool`) | unavailable ("ConnectTimeout") | same |
| Timeout while sending (`write`) | unavailable ("ConnectionError") | same |
| Other timeout (no answer in time) | timeout ("timeout") | same |
| Connection refused, reset or broken; a proxy that refuses the connection | unavailable ("ConnectionError") | same |
| Other transport error (decoding, protocol, redirects), invalid address | timeout (its class name) | same |
| No answer: empty or not JSON, a tool call, a body or response that cannot be read | invalid ("not json") | same |
| JSON that is not the answer type | invalid ("unknown tool") | same |

Workers AI by status: 401, 403, 404, 429, 502, 503, 504 unavailable; 408 and other 5xx timeout; other invalid.
No other provider is ever tried (ADR-0018, no fallback). The messages are fixed words and status codes, never the
provider's text, so a token or message text in an error body cannot reach a log or an audit reason.
"""

from __future__ import annotations

from pydantic_ai.exceptions import (
    AgentRunError,
    ModelAPIError,
    ModelConnectionError,
    ModelHTTPError,
    ModelRequestTimeout,
    ModelTimeoutError,
    ToolRetryError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)

from zalo_order_assistant.shared.model_adapter.errors import ModelInvalid, ModelTimeout, ModelUnavailable
from zalo_order_assistant.shared.model_adapter.settings import CLOUDFLARE

# every call would fail alike: token refused, rate limit or quota, gateway or service down, model missing
CLOUDFLARE_SYSTEMIC = frozenset({401, 403, 404, 429, 502, 503, 504})
NOT_JSON, UNKNOWN_TOOL = "not json", "unknown tool"

Failure = ModelUnavailable | ModelTimeout | ModelInvalid


def to_failure(error: AgentRunError, provider: str) -> Failure:
    if isinstance(error, ModelHTTPError):
        return _status(error.status_code, provider)
    if isinstance(error, ModelTimeoutError):
        if error.phase in ("connect", "pool"):  # never sent: the provider is not there (before: ConnectTimeout)
            return ModelUnavailable("ConnectTimeout")
        if error.phase == "write":  # as requests reported it, a broken connection
            return ModelUnavailable("ConnectionError")
        return ModelTimeout("timeout")
    if isinstance(error, ModelConnectionError):
        root = _root(error)
        if error.phase is not None or root == "ProxyError":  # refused, reset or broken; a proxy refusing CONNECT
            return ModelUnavailable("ConnectionError")
        return ModelTimeout(root)  # decoding, protocol, redirects: as requests' other errors before
    if isinstance(error, ModelRequestTimeout):
        return ModelTimeout("timeout")
    if isinstance(error, UnexpectedModelBehavior):  # also the empty or malformed response errors of the API
        return ModelInvalid(_shape(error))
    if isinstance(error, UsageLimitExceeded):  # the only one reachable: a tool call, which is no answer (rule 5)
        return ModelInvalid(NOT_JSON)
    if isinstance(error, ModelAPIError):
        if isinstance(error.__cause__, ValueError):  # a 200 whose body is not JSON (JSON or Unicode decode error)
            return ModelInvalid(NOT_JSON)
        return ModelTimeout(type(error).__name__)
    return ModelInvalid(type(error).__name__)


def _status(status: int, provider: str) -> Failure:
    name = "cloudflare" if provider == CLOUDFLARE else "ollama"
    if provider == CLOUDFLARE:
        if status in CLOUDFLARE_SYSTEMIC:
            return ModelUnavailable(f"{name} {status}")
        if status == 408 or status >= 500:
            return ModelTimeout(f"{name} {status}")
        return ModelInvalid(f"{name} {status}")
    if status == 404:  # {"error": "model '...' not found"}
        return ModelUnavailable("model missing")
    if status >= 500:
        return ModelTimeout(f"{name} {status}")
    return ModelInvalid(f"{name} {status}")


def _shape(error: UnexpectedModelBehavior) -> str:
    """ "not json" when the answer could not be read as JSON, "unknown tool" when it is JSON of another shape."""
    cause = error.__cause__
    if not isinstance(cause, ToolRetryError):
        return NOT_JSON  # the response itself was empty or malformed
    details = cause.tool_retry.content
    if not isinstance(details, list):  # no text at all ("Please return text."): an empty or blank answer
        return NOT_JSON
    if any(isinstance(d, dict) and d.get("type") == "json_invalid" for d in details):
        return NOT_JSON
    return UNKNOWN_TOOL  # JSON, but not of the answer type


def _root(error: BaseException) -> str:
    """The class name of the transport library's error under the runtime's and the SDK's wrappers."""
    while error.__cause__ is not None:
        error = error.__cause__
    return type(error).__name__
