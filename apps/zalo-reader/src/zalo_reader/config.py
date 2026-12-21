"""The Zalo reader's settings, from the environment and `.env` (preorder 2.design.md). Only the reader knows the browser
and the Zalo selectors."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path


def parse_time_span(name: str, value: str | None, default: timedelta) -> timedelta:
    """`HH:MM` as a time span: `01:00` is one hour, `36:30` a day and a half and half an hour. Empty = `default`."""
    if value is None or not value.strip():
        return default
    m = re.fullmatch(r"(\d+):([0-5]\d)", value.strip())
    if m is None:
        raise ValueError(f"{name} must be a time span HH:MM, such as 01:00: {value!r}")
    return timedelta(hours=int(m[1]), minutes=int(m[2]))


@dataclass(frozen=True)
class ReaderConfig:
    backfill_time: timedelta = timedelta(hours=1)  # only read this far back; 0 = the whole history
    poll_interval_seconds: float = 2.0
    selectors_path: Path | None = None  # None = the selectors.json shipped with this package
    zalo_groups: tuple[str, ...] = ()  # titles of the groups to read, next to every private chat; () = every group
    zalo_url: str = "https://chat.zalo.me"
    pw_session: str = "zalo"
    pw_profile_dir: Path = Path("./data/browser-profile")
    browser_headed: bool = False  # headless by default; set BROWSER_HEADED=true to see the window (first QR login)
    browser_max_restarts: int = 3
    backfill_max_steps: int = 500
    backfill_settle_seconds: float = 0.6
    qr_ttl_seconds: float = 90.0  # how long a stored login QR code counts as valid (preorder design §4)
    qr_refresh_seconds: float = 60.0  # the same unchanged code is stored again after this long

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> ReaderConfig:
        e = os.environ if env is None else env
        d = cls()

        def get(name: str, default: object) -> str:
            v = e.get(name)
            return v if v not in (None, "") else str(default)

        sel = e.get("SELECTORS_PATH")
        return cls(
            backfill_time=parse_time_span("BACKFILL_TIME", e.get("BACKFILL_TIME"), d.backfill_time),
            poll_interval_seconds=float(get("POLL_INTERVAL_SECONDS", d.poll_interval_seconds)),
            selectors_path=Path(sel) if sel else None,
            zalo_groups=tuple(t.strip() for t in (e.get("ZALO_CHAT") or "").split(",") if t.strip()),
            zalo_url=get("ZALO_URL", d.zalo_url),
            pw_session=get("PW_SESSION", d.pw_session),
            pw_profile_dir=Path(get("PW_PROFILE_DIR", d.pw_profile_dir)),
            browser_headed=get("BROWSER_HEADED", d.browser_headed).strip().lower() in ("1", "true", "yes"),
            browser_max_restarts=int(get("BROWSER_MAX_RESTARTS", d.browser_max_restarts)),
            backfill_max_steps=int(get("BACKFILL_MAX_STEPS", d.backfill_max_steps)),
            backfill_settle_seconds=float(get("BACKFILL_SETTLE_SECONDS", d.backfill_settle_seconds)),
            qr_ttl_seconds=float(get("QR_TTL_SECONDS", d.qr_ttl_seconds)),
            qr_refresh_seconds=float(get("QR_REFRESH_SECONDS", d.qr_refresh_seconds)),
        )


@dataclass(frozen=True)
class Config:
    reader: ReaderConfig
    supabase_url: str
    api_key: str = field(repr=False)  # the reader's own key (ADR-0027); never logged
    publish_timeout_seconds: float = 30.0
    retry_max_backoff_seconds: float = 60.0
    login_qr_timeout_seconds: float = 10.0

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        e = os.environ if env is None else env
        url, key = (e.get("SUPABASE_URL") or "").strip(), (e.get("SUPABASE_API_KEY") or "").strip()
        if not url or not key:
            raise ValueError("SUPABASE_URL and SUPABASE_API_KEY must be set")
        return cls(
            ReaderConfig.from_env(dict(e)),
            url,
            key,
            float(e.get("PUBLISH_TIMEOUT_SECONDS") or 30.0),
            float(e.get("RETRY_MAX_BACKOFF_SECONDS") or 60.0),
            float(e.get("LOGIN_QR_TIMEOUT_SECONDS") or 10.0),
        )

    @property
    def secrets(self) -> list[str]:
        return [self.api_key]
