from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from .contracts import RequestBody

Topic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\x00]+$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000, pattern=r"^[^\x00]*$")]
Interpretation = Annotated[str, StringConstraints(strip_whitespace=True, max_length=6000, pattern=r"^[^\x00]*$")]
Limitations = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00]*$")]
Version = Annotated[int, Field(ge=1)]


class Fragment(RequestBody):
    book_id: UUID
    section_id: UUID
    offset_char: Annotated[int, Field(ge=0, le=10_000_000, multiple_of=3000)]


class Connection(RequestBody):
    topic: Topic
    similarities: Text = ""
    differences: Text = ""
    interpretation: Interpretation = ""
    limitations: Limitations = ""
    book_ids: Annotated[list[UUID], Field(min_length=2, max_length=20)]
    fragments: Annotated[list[Fragment], Field(max_length=100)] = []

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.book_ids)) != len(self.book_ids):
            raise ValueError("Duplicate books")
        keys = [(f.book_id, f.section_id, f.offset_char) for f in self.fragments]
        if len(set(keys)) != len(keys) or any(f.book_id not in self.book_ids for f in self.fragments):
            raise ValueError("Invalid fragments")
        return self


class ConnectionEdit(Connection):
    version: Version


class Confirm(RequestBody):
    version: Version
    reviewed: bool
