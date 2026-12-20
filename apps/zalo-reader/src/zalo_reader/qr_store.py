"""The Zalo Login API (supabase/functions/zalo-login/openapi.yaml) as a `LoginQrStore`: `PUT` and `DELETE`
`/functions/v1/zalo-login/qr` with the restaurant's API key. Nothing here puts the image in an error or a log."""

from __future__ import annotations

import requests

from zalo_reader.events import LoginQr
from zalo_reader.ports import LoginQrUnavailable


class SupabaseLoginQrStore:
    def __init__(
        self, supabase_url: str, api_key: str, *, timeout: float = 10.0, session: requests.Session | None = None
    ) -> None:
        self._url = f"{supabase_url.rstrip('/')}/functions/v1/zalo-login/qr"
        self._key, self._timeout = api_key, timeout
        self._http = session or requests.Session()

    def put(self, qr: LoginQr) -> None:
        self._send(
            "PUT",
            json={
                "image": qr.image,
                "captured_at": qr.captured_at.isoformat(),
                "expires_at": qr.expires_at.isoformat(),
            },
        )

    def clear(self) -> None:
        self._send("DELETE")

    def _send(self, method: str, **kw: object) -> None:
        try:
            r = self._http.request(method, self._url, timeout=self._timeout, headers={"x-api-key": self._key}, **kw)  # type: ignore[arg-type]
        except requests.RequestException as e:
            raise LoginQrUnavailable(f"login qr {method}: {type(e).__name__}") from e
        if r.status_code != 204:
            raise LoginQrUnavailable(f"login qr {method}: HTTP {r.status_code}")

    def close(self) -> None:
        self._http.close()
