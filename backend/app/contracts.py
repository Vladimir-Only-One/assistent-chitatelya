from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NewDialog(RequestBody):
    title: str = Field(default="Тестовый диалог", min_length=1, max_length=80)


class SendMessage(RequestBody):
    request_key: UUID
    content: str | None = Field(default=None, min_length=1, max_length=2000)
    retry_of: UUID | None = None

    @model_validator(mode="after")
    def validate_intent(self):
        if (self.content is None) == (self.retry_of is None):
            raise ValueError("Exactly one of content and retry_of is required")
        return self


class NewJob(RequestBody):
    request_key: UUID
    type: Literal["demo"]
    text: str = Field(min_length=1, max_length=2000)
    simulate_failure: bool = False


class Profile(BaseModel):
    id: UUID
    username: str
    created_at: datetime


class Dialog(BaseModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class Operation(BaseModel):
    id: UUID
    message_id: UUID
    retry_of: UUID | None
    correlation_id: UUID
    model: str | None
    status: Literal["pending", "succeeded", "failed"]
    error_code: str | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    duration_ms: int | None
    created_at: datetime


class Message(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    turn: int
    created_at: datetime
    operation_id: UUID | None


class History(BaseModel):
    messages: list[Message]
    operations: list[Operation]
    max_chars: int
    max_attempts: int


class DemoResult(BaseModel):
    lines: int
    words: int


class Job(BaseModel):
    id: UUID
    type: Literal["demo"]
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    attempts: int
    max_attempts: int
    progress: int
    error_code: str | None
    created_at: datetime
    updated_at: datetime
    result: DemoResult | None
