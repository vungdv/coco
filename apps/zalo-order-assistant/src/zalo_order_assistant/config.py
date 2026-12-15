"""Settings from the environment and `.env` (spec §2.7). Each part reads its own; `Config` holds them all."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from zalo_order_assistant.order_assistant.voice import VoiceConfig
from zalo_order_assistant.order_assistant.zalo import ZaloConfig
from zalo_order_assistant.order_publisher import PublisherConfig
from zalo_order_assistant.zalo_reader import ReaderConfig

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
    queue_db_path: Path = Path("./data/intake.db")
    audit_db_path: Path = Path("./data/audit.db")  # before ADR-0019: read once, moved into the queue
    queue_retention_days: float = 7.0  # how long a handled event's key is kept; never shorter than the backfill

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> PipelineConfig:
        e = os.environ if env is None else env
        d = cls()
        cfg = cls(
            max_attempts=int(e.get("MAX_ATTEMPTS") or d.max_attempts),
            retry_max_backoff_seconds=float(e.get("RETRY_MAX_BACKOFF_SECONDS") or d.retry_max_backoff_seconds),
            include_own_messages=env_bool(e.get("INCLUDE_OWN_MESSAGES"), d.include_own_messages),
            queue_db_path=Path(e.get("QUEUE_DB_PATH") or d.queue_db_path),
            audit_db_path=Path(e.get("AUDIT_DB_PATH") or d.audit_db_path),
            queue_retention_days=float(e.get("QUEUE_RETENTION_DAYS") or d.queue_retention_days),
        )
        if cfg.max_attempts < 1:
            raise ValueError("MAX_ATTEMPTS must be at least 1")
        if cfg.queue_retention_days <= 0:
            raise ValueError("QUEUE_RETENTION_DAYS must be more than 0")
        return cfg


@dataclass(frozen=True)
class Config:
    pipeline: PipelineConfig
    reader: ReaderConfig
    zalo: ZaloConfig
    publisher: PublisherConfig = field(repr=False)
    voice: VoiceConfig = field(default_factory=VoiceConfig)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        config = cls(
            PipelineConfig.from_env(env),
            ReaderConfig.from_env(env),
            ZaloConfig.from_env(env),
            PublisherConfig.from_env(env),
            VoiceConfig.from_env(env),
        )
        days, kept = config.reader.backfill_days, config.pipeline.queue_retention_days
        if 0 < days > kept:
            raise ValueError(f"QUEUE_RETENTION_DAYS ({kept:g}) must not be less than BACKFILL_DAYS ({days:g})")
        if days <= 0:  # the whole history is read, which no retention covers
            log.warning("backfill_whole_history: a message older than %g days is handled again at each read", kept)
        return config

    @property
    def secrets(self) -> list[str]:
        tokens = (self.publisher.api_key, self.zalo.cloudflare_api_token, self.voice.cloudflare_api_token)
        return list(dict.fromkeys(s for s in tokens if s))
