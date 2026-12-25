from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from .contracts import RequestBody

Kind = Literal["belief", "reasoning", "life_context", "open_question"]
Origin = Literal["direct_statement", "observation", "hypothesis"]
Actuality = Literal["current", "past", "uncertain"]
Confirmation = Literal["unconfirmed", "confirmed", "rejected"]
LinkKind = Literal["supports", "tension", "clarifies"]
Version = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]
Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200, pattern=r"^[^\x00]*$")]
ContextText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^[^\x00]*$")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=240, pattern=r"^[^\x00]*$")]


class ManualSource(RequestBody):
    kind: Literal["manual"]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400, pattern=r"^[^\x00]*$")]
    occurred_on: date | None = None


class MessageSource(RequestBody):
    kind: Literal["message"]
    message_id: UUID


class ExistingSource(RequestBody):
    kind: Literal["existing"]
    source_id: UUID


SourceInput = Annotated[ManualSource | MessageSource | ExistingSource, Field(discriminator="kind")]
SourcesInput = Annotated[list[SourceInput], Field(max_length=3)]


class PortraitFields(RequestBody):
    kind: Kind
    content: Content
    origin: Origin
    actuality: Actuality = "current"
    arguments: ContextText | None = None
    conditions: ContextText | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    topic_id: UUID | None = None

    @field_validator("arguments", "conditions")
    @classmethod
    def empty_context(cls, value):
        return value or None

    @model_validator(mode="after")
    def period_order(self):
        if self.valid_from and self.valid_until and self.valid_from > self.valid_until:
            raise ValueError("Invalid period")
        return self


class NewPortrait(PortraitFields):
    sources: SourcesInput = Field(default_factory=list)
    reason: Reason | None = None


class EditPortrait(RequestBody):
    version: Version
    kind: Kind | None = None
    content: Content | None = None
    origin: Origin | None = None
    actuality: Actuality | None = None
    arguments: ContextText | None = None
    conditions: ContextText | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    topic_id: UUID | None = None
    sources: SourcesInput = Field(default_factory=list)
    reason: Reason | None = None


class ReviewPortrait(RequestBody):
    version: Version
    confirmation: Confirmation
    reason: Reason | None = None


class CreatePortraitLink(RequestBody):
    version: Version
    target_id: UUID
    kind: LinkKind


class PortraitSummary(PortraitFields):
    id: UUID
    version: int
    confirmation: Confirmation
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    active: bool


class PortraitSource(BaseModel):
    id: UUID
    kind: Literal["manual", "message"]
    text: str | None
    occurred_on: date
    message_id: UUID | None
    dialog_id: UUID | None
    excerpt: str | None = None


class PortraitLink(BaseModel):
    id: UUID
    from_id: UUID
    to_id: UUID
    kind: LinkKind
    created_at: datetime


class PortraitItem(PortraitSummary):
    sources: list[PortraitSource]
    links: list[PortraitLink]


class PortraitSnapshot(PortraitFields):
    confirmation: Confirmation
    reviewed_at: datetime | None
    sources: list[PortraitSource]
    links: list[PortraitLink]
    redacted_links: bool = False


class PortraitChange(BaseModel):
    version: int
    actor_id: UUID
    action: Literal["created", "edited", "reviewed", "link_added", "link_removed", "related_deleted", "interview_source_removed"]
    reason: str | None
    previous: PortraitSnapshot | None
    current: PortraitSnapshot
    changed_at: datetime


class ExportItem(PortraitItem):
    history: list[PortraitChange]


class PortraitExport(BaseModel):
    format_version: Literal[1] = 1
    exported_at: datetime
    items: list[ExportItem]
