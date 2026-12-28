from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from .contracts import RequestBody

Genre = Literal["fiction", "philosophy", "education"]
ChunkSize = Literal[800, 1400]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=700)]
Quote = Annotated[str, StringConstraints(min_length=1, max_length=240)]


class StartWork(RequestBody):
    genre: Genre = "fiction"
    chunk_size: ChunkSize = 800
    new_version: bool = False


class SearchWork(RequestBody):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    limit: Annotated[int, Field(ge=1, le=10)] = 5


class Claim(RequestBody):
    kind: Literal["event", "character", "conflict", "theme", "thesis", "argument", "objection", "concept", "interpretation"]
    text: Text
    chunk_id: UUID
    quote: Quote | None


class ChunkAnalysis(RequestBody):
    summary: Text
    claims: Annotated[list[Claim], Field(max_length=5)]
    limitation: Text | None


class Connection(RequestBody):
    text: Text
    chunk_ids: Annotated[list[UUID], Field(min_length=2, max_length=4)]


class WorkModel(RequestBody):
    summary: Text
    themes: Annotated[list[Text], Field(max_length=12)]
    claims: Annotated[list[Claim], Field(max_length=20)]
    connections: Annotated[list[Connection], Field(max_length=8)]
    limitations: Annotated[list[Text], Field(max_length=8)]
