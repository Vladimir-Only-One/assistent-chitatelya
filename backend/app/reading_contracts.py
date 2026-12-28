from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from .contracts import RequestBody

Mode = Literal["neutral", "moderate", "deep"]
Pages = Literal["1-2", "3-4", "5-6", "6-8"]
Goal = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^[^\x00]*$")]
Prose = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500, pattern=r"^[^\x00]*$")]
Quote = Annotated[str, StringConstraints(min_length=1, max_length=240)]
NoteKind = Literal["meaning", "interpretation", "personal", "alternative", "external", "question"]
WORD_RANGES = {"1-2": (275, 550), "3-4": (825, 1100), "5-6": (1375, 1650), "6-8": (1650, 2200)}


class ContextChoice(RequestBody):
    id: UUID
    version: Annotated[int, Field(ge=1)]


class ReadingOptions(RequestBody):
    run_id: UUID
    goal: Goal = ""
    mode: Mode = "neutral"
    pages: Pages = "1-2"
    context: Annotated[list[ContextChoice], Field(max_length=6)] = Field(default_factory=list)
    context_mode: Literal['current', 'historical'] = 'current'
    history_at: AwareDatetime | None = None
    history_token: str | None = None
    source_essay_id: UUID | None = None

    @model_validator(mode='after')
    def historical_fields(self):
        if self.context_mode == 'historical':
            if self.history_at is None or not self.history_token:
                raise ValueError('Historical selection requires a date and preview token')
        elif self.history_at or self.history_token or self.source_essay_id:
            raise ValueError('Historical fields require historical mode')
        return self


class NewReading(ReadingOptions):
    request_key: UUID


class ReadingPreview(RequestBody):
    run_id: UUID
    goal: Goal = ""
    context_mode: Literal['current', 'historical'] = 'current'
    history_at: AwareDatetime | None = None

    @model_validator(mode='after')
    def historical_fields(self):
        if (self.context_mode == 'historical') != (self.history_at is not None):
            raise ValueError('Historical preview requires a date')
        return self


class Paragraph(RequestBody):
    text: Prose
    sources: Annotated[list[UUID], Field(min_length=1, max_length=4)]


class Note(RequestBody):
    paragraph: Annotated[int, Field(ge=0, le=59)]
    kind: NoteKind
    text: Prose
    chunk_id: UUID | None
    quote: Quote | None
    translation: Quote | None
    context_id: UUID | None
    context_version: Annotated[int, Field(ge=1)] | None
    provenance: Literal["book", "interpretation", "portrait", "unverified", "reflection"]


class EssayDraft(RequestBody):
    paragraphs: Annotated[list[Paragraph], Field(min_length=1, max_length=60)]
    notes: Annotated[list[Note], Field(max_length=24)]
    limitations: Annotated[list[Prose], Field(max_length=8)]
