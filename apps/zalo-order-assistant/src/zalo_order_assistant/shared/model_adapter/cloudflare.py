"""Hosted provider: Cloudflare Workers AI, OpenAI-compatible chat endpoint (docs/architecture/llm-routing.md §2).

The endpoint and JSON mode for the chosen model are not yet confirmed against the live service (zalo-intake task 15).
The token is only ever sent in the Authorization header; no error message carries it.
"""

from __future__ import annotations

import json

import requests

from zalo_order_assistant.shared.model_adapter.errors import ModelInvalid, ModelTimeout, ModelUnavailable

BASE_URL = "https://api.cloudflare.com/client/v4/accounts"
# every call would fail alike: token refused, rate limit or quota, gateway or service down, model missing
SYSTEMIC_STATUSES = frozenset({401, 403, 404, 429, 502, 503, 504})


class CloudflareChatModel:
    def __init__(
        self, model: str, account_id: str, token: str, timeout: float, session: requests.Session | None = None
    ) -> None:
        self.model, self.timeout = model, timeout
        self.url = f"{BASE_URL}/{account_id}/ai/v1/chat/completions"
        self._token = token
        self.http = session or requests.Session()

    def chat_json(self, system: str, user: str, *, timeout: float | None = None) -> object:
        try:
            r = self.http.post(
                self.url,
                headers={"Authorization": f"Bearer {self._token}"},
                json={
                    "model": self.model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                },
                timeout=self.timeout if timeout is None else min(self.timeout, timeout),
            )
        except requests.ConnectionError as e:
            raise ModelUnavailable(type(e).__name__) from e
        except requests.Timeout as e:
            raise ModelTimeout("timeout") from e
        except requests.RequestException as e:
            raise ModelTimeout(type(e).__name__) from e
        if r.status_code in SYSTEMIC_STATUSES:
            raise ModelUnavailable(f"cloudflare {r.status_code}")
        if r.status_code == 408 or r.status_code >= 500:
            raise ModelTimeout(f"cloudflare {r.status_code}")
        if r.status_code != 200:
            raise ModelInvalid(f"cloudflare {r.status_code}")
        try:
            return json.loads(r.json()["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise ModelInvalid("not json") from e
