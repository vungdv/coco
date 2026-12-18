"""Settings from the environment and `.env` (spec §2.7). Each part reads its own; `Config` holds them all."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from assistant.order_assistant.preorder import PreorderConfig
from assistant.order_assistant.voice import VoiceConfig
from assistant.order_publisher import PublisherConfig

log = logging.getLogger(__name__)


def env_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    v = value.strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"not a boolean: {value!r}")


@dataclass(frozen=True)
class PipelineConfig:
    max_attempts: int = 5
    retry_max_backoff_seconds: float = 60.0
    include_own_messages: bool = False
    journal_db_path: Path = Path("./data/intake.db")  # the journal of outcomes; the queue itself is in Supabase
    audit_db_path: Path = Path("./data/audit.db")  # before ADR-0019: read once, moved into the queue
    state_db_path: Path = Path("./data/acked.db")  # before ADR-0019: the keys of handled messages, moved too

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> PipelineConfig:
        e = os.environ if env is None else env
        d = cls()
        cfg = cls(
            max_attempts=int(e.get("MAX_ATTEMPTS") or d.max_attempts),
            retry_max_backoff_seconds=float(e.get("RETRY_MAX_BACKOFF_SECONDS") or d.retry_max_backoff_seconds),
            include_own_messages=env_bool(e.get("INCLUDE_OWN_MESSAGES"), d.include_own_messages),
            # QUEUE_DB_PATH is the older name of the same file
            journal_db_path=Path(e.get("JOURNAL_DB_PATH") or e.get("QUEUE_DB_PATH") or d.journal_db_path),
            audit_db_path=Path(e.get("AUDIT_DB_PATH") or d.audit_db_path),
            state_db_path=Path(e.get("STATE_DB_PATH") or d.state_db_path),
        )
        if cfg.max_attempts < 1:
            raise ValueError("MAX_ATTEMPTS must be at least 1")
        return cfg


@dataclass(frozen=True)
class Config:
    pipeline: PipelineConfig
    zalo: PreorderConfig
    publisher: PublisherConfig = field(repr=False)
    voice: VoiceConfig = field(default_factory=VoiceConfig)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        config = cls(
            PipelineConfig.from_env(env),
            PreorderConfig.from_env(env),
            PublisherConfig.from_env(env),
            VoiceConfig.from_env(env),
        )
        return config

    @property
    def secrets(self) -> list[str]:
        tokens = (self.publisher.api_key, self.zalo.cloudflare_api_token, self.voice.cloudflare_api_token)
        return list(dict.fromkeys(s for s in tokens if s))
