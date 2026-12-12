"""Cloudflare Workers AI client, through its OpenAI-compatible chat completions endpoint (ADR-0017).

Same Llm port, prompt and answer parser as the Ollama client. The token is sent only as a Bearer header and is never
logged. Only the message text and its created date reach Cloudflare, never the sender (zalo-intake 9.6).
"""

from __future__ import annotations

from datetime import date

import requests

from zalo_order_assistant.order_extractor.llm import (
    Answer,
    LlmInvalid,
    LlmTimeout,
    LlmUnavailable,
    parse_answer,
    parse_content,
    system_prompt,
)

BASE_URL = "https://api.cloudflare.com/client/v4/accounts"


class CloudflareLlm:
    def __init__(
        self,
        model: str,
        account_id: str,
        api_token: str,
        timeout: float,
        session: requests.Session | None = None,
        base_url: str = BASE_URL,
    ) -> None:
        self.model, self.timeout = model, timeout
        self.url = f"{base_url.rstrip('/')}/{account_id}/ai/v1/chat/completions"
        self.http = session or requests.Session()
        self.headers = {"Authorization": f"Bearer {api_token}"}

    def classify(self, text: str, created: date, day: date | None = None) -> Answer:
        user = "MESSAGE (data):\n<<<\n" + text + "\n>>>"
        return parse_answer(self.chat_json(system_prompt(created, day), user))

    def chat_json(self, system: str, user: str) -> object:
        try:
            r = self.http.post(
                self.url,
                headers=self.headers,
                json={
                    "model": self.model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                },
                timeout=self.timeout,
            )
        except requests.ConnectionError as e:
            raise LlmUnavailable(type(e).__name__) from e
        except requests.Timeout as e:
            raise LlmTimeout("timeout") from e
        except requests.RequestException as e:
            raise LlmTimeout(type(e).__name__) from e
        if r.status_code in (401, 403, 404, 429):  # bad token, no access, unknown model, quota: all messages alike
            raise LlmUnavailable(f"cloudflare {r.status_code}")
        if r.status_code == 408 or r.status_code >= 500:
            raise LlmTimeout(f"cloudflare {r.status_code}")
        if r.status_code != 200:
            raise LlmInvalid(f"cloudflare {r.status_code}")
        try:
            content = r.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise LlmInvalid("bad response") from e
        return parse_content(content)
