from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

from .contracts import RequestBody

InterestStatus = Literal["unexplored", "sustained", "situational", "potential", "not_interested", "do_not_discuss"]
InterestVersion = Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]
ShortInterestText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]*$")]


class NewInterestTopic(RequestBody):
    name: ShortInterestText
    parent_id: UUID | None = None


class EditInterestTopic(RequestBody):
    version: InterestVersion
    name: ShortInterestText | None = None
    parent_id: UUID | None = None

    @model_validator(mode="after")
    def check_fields(self):
        fields = self.model_fields_set
        if ("name" in fields and self.name is None) or not fields.intersection({"name", "parent_id"}):
            raise ValueError("Name or parent required")
        return self


class InterestValues(BaseModel):
    status: InterestStatus = "unexplored"
    motives: list[ShortInterestText] = Field(default_factory=list, max_length=10)
    note: str | None = Field(default=None, max_length=2000, pattern=r"^[^\x00]*$")


class SaveInterestPreference(RequestBody, InterestValues):
    version: InterestVersion
    status: InterestStatus


class InterestPreference(InterestValues):
    created_at: datetime
    updated_at: datetime


class InterestTopic(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None
    source: Literal["catalog", "personal"]
    version: int
    preference: InterestPreference | None
    created_at: datetime
    updated_at: datetime


class TopicSnapshot(BaseModel):
    name: str
    parent_id: UUID | None = None
    parent_name: str | None = None
    parent_removed: bool = False


class InterestChange(BaseModel):
    version: int
    kind: Literal["topic_created", "topic_updated", "preference_saved", "preference_reset"]
    changed_at: datetime
    previous: TopicSnapshot | InterestValues | None
    current: TopicSnapshot | InterestValues | None
