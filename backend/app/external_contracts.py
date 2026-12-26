from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from .contracts import RequestBody

QueryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$")]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00]*$")]
Version = Annotated[int, Field(ge=1)]


class SearchPreview(RequestBody):
    query: QueryText
    book_id: UUID | None = None
    question_id: UUID | None = None


class Consent(RequestBody):
    consent: bool


class MaterialEdit(RequestBody):
    version: Version
    state: Literal["saved", "rejected"]
    note: Note = ""
    reviewed: bool = False
    book_id: UUID | None = None
    question_id: UUID | None = None
