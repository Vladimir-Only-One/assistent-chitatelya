from urllib.parse import urlsplit
import os
from typing import Literal
from pathlib import Path
from decimal import Decimal
from datetime import datetime, timezone, timedelta

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .passwords import valid_hash


def privacy_journal_path(storage: Path, configured: Path | None = None) -> Path:
    storage = Path(os.path.abspath(storage))
    directory = Path(os.path.abspath(configured or storage.parent / "privacy-journal"))
    if directory == storage or storage in directory.parents or directory in storage.parents:
        raise ValueError("Deletion journal must be separate from book storage.")
    return directory


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    database_url: SecretStr = SecretStr("postgresql://reader:reader-local@127.0.0.1:5432/reader")
    app_origin: str = "http://127.0.0.1:8080"
    access_mode: Literal["local", "cloud"] = "local"
    cloud_password_hash: SecretStr = SecretStr("")
    public_demo_enabled: bool = False
    public_demo_starts_at: datetime | None = None
    public_demo_expires_at: datetime | None = None
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = ""
    openai_timeout_seconds: int = Field(default=30, ge=2, le=120)
    openai_max_output_tokens: int = Field(default=512, ge=16, le=2048)
    ai_external_enabled: bool = False
    ai_policy_file: Path | None = None
    full_reading_approval_file: Path | None = None
    ai_policy_json: SecretStr = SecretStr("")
    full_reading_approval_json: SecretStr = SecretStr("")
    cloud_ai_starts_at: datetime | None = None
    cloud_ai_expires_at: datetime | None = None
    chat_provider: Literal["fixture", "openai"] = "fixture"
    interview_provider: Literal["fixture", "openai"] = "fixture"
    book_storage_dir: Path = Path(__file__).resolve().parents[2] / ".local" / "books"
    privacy_journal_dir: Path | None = None
    cloud_storage_root: Path | None = None
    book_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    work_provider: Literal["fixture", "openai"] = "fixture"
    work_openai_approved: bool = False
    work_analysis_model: str = ""
    work_embedding_model: str = ""
    work_embedding_dimensions: int = Field(default=64, ge=8, le=2000)
    work_max_requests: int = Field(default=250, ge=3, le=1000)
    reading_provider: Literal["fixture"] = "fixture"
    external_provider: Literal["fixture", "disabled"] = "fixture"
    external_requests_per_day: int = Field(default=20, ge=1, le=1000)
    external_daily_budget: Decimal = Field(default=Decimal("0"), ge=0, le=10000, decimal_places=6)
    voice_provider: Literal["fixture", "disabled"] = "fixture"
    voice_max_bytes: int = Field(default=4 * 1024 * 1024, ge=1024, le=8 * 1024 * 1024)
    voice_max_seconds: int = Field(default=30, ge=1, le=60)
    voice_requests_per_day: int = Field(default=30, ge=1, le=1000)
    voice_daily_budget: Decimal = Field(default=Decimal("0"), ge=0, le=10000, decimal_places=6)
    chat_max_chars: int = Field(default=1000, ge=100, le=2000)
    chat_history_chars: int = Field(default=3000, ge=0, le=10000)
    chat_requests_per_minute: int = Field(default=8, ge=1, le=60)
    chat_max_attempts: int = Field(default=3, ge=1, le=5)
    chat_max_pending: int = Field(default=2, ge=1, le=8)
    jobs_max_pending: int = Field(default=8, ge=1, le=50)
    jobs_requests_per_minute: int = Field(default=12, ge=1, le=60)
    jobs_max_attempts: int = Field(default=3, ge=2, le=5)
    job_lease_seconds: int = Field(default=12, ge=3, le=120)
    worker_poll_seconds: float = Field(default=1, ge=0.1, le=5)
    worker_stale_seconds: int = Field(default=6, ge=2, le=120)
    demo_step_seconds: float = Field(default=2, ge=0, le=10)

    @model_validator(mode="after")
    def check_runtime_limits(self):
        origin = urlsplit(self.app_origin)
        if self.access_mode == "local":
            if self.public_demo_enabled:
                raise ValueError("Public demo requires cloud mode")
            if (origin.scheme != "http" or origin.hostname != "127.0.0.1"
                    or self.app_origin != f"http://{origin.netloc}" or origin.username is not None):
                raise ValueError("Local APP_ORIGIN must be an HTTP loopback origin on 127.0.0.1")
        else:
            if (origin.scheme != "https" or not origin.hostname or origin.username is not None
                    or self.app_origin != f"https://{origin.netloc}" or "*" in origin.netloc
                    or not valid_hash(self.cloud_password_hash.get_secret_value())):
                raise ValueError("Cloud access requires an exact HTTPS origin and a valid password hash")
            try:
                origin.port
            except ValueError:
                raise ValueError("Invalid cloud origin port") from None
            if self.public_demo_enabled:
                start, end = self.public_demo_starts_at, self.public_demo_expires_at
                if (not start or not end or start.utcoffset() is None or end.utcoffset() is None
                        or not timedelta(0) < end - start <= timedelta(days=7)
                        or not self.cloud_storage_root or not self.cloud_storage_root.is_absolute()):
                    raise ValueError("Public demo requires a bounded window and persistent storage")
                root = self.cloud_storage_root / "public-demo"
                object.__setattr__(self, "cloud_storage_root", root)
                object.__setattr__(self, "book_storage_dir", root / "books")
                object.__setattr__(self, "privacy_journal_dir", root / "privacy-journal")
            if (self.chat_provider != "fixture"
                    or self.interview_provider != "fixture" or self.work_provider != "fixture"
                    or self.work_openai_approved):
                raise ValueError("Cloud AI is restricted to explicitly approved full readings")
            if self.ai_external_enabled:
                if (not self.openai_api_key.get_secret_value().strip() or self.openai_model != "gpt-6-luna"
                        or (not self.public_demo_enabled and not (self.ai_policy_file or self.ai_policy_json.get_secret_value().strip()))
                        or (not self.public_demo_enabled and not (self.full_reading_approval_file or self.full_reading_approval_json.get_secret_value().strip()))
                        or not self.cloud_ai_starts_at or not self.cloud_ai_expires_at
                        or self.cloud_ai_starts_at.utcoffset() is None or self.cloud_ai_expires_at.utcoffset() is None
                        or not 0 < (self.cloud_ai_expires_at - self.cloud_ai_starts_at).total_seconds() <= 7 * 86400
                        or (self.public_demo_enabled and (self.cloud_ai_starts_at < self.public_demo_starts_at
                            or self.cloud_ai_expires_at > self.public_demo_expires_at))):
                    raise ValueError("Cloud AI requires a bounded approval window and explicit policy")
        if self.job_lease_seconds <= self.demo_step_seconds + self.worker_poll_seconds:
            raise ValueError("Job lease must exceed step delay plus poll delay")
        if self.worker_stale_seconds <= max(self.demo_step_seconds, self.worker_poll_seconds):
            raise ValueError("Worker heartbeat threshold must exceed step and poll delays")
        return self

    def public_demo_active(self) -> bool:
        return bool(self.public_demo_enabled and self.public_demo_starts_at and self.public_demo_expires_at
                    and self.public_demo_starts_at <= datetime.now(timezone.utc) < self.public_demo_expires_at)

    @property
    def llm_configured(self) -> bool:
        return bool(self.openai_api_key.get_secret_value().strip() and self.openai_model.strip())

    @property
    def llm_pending_seconds(self) -> int:
        return self.openai_timeout_seconds * 4 + 15
