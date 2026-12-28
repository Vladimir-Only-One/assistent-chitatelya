import re
from typing import Protocol

from .errors import Problem
from .reading_contracts import EssayDraft, WORD_RANGES

NOTE_PROVENANCE = {"meaning": "book", "interpretation": "interpretation", "personal": "portrait",
                   "alternative": "interpretation", "external": "unverified", "question": "reflection"}


def word_count(text):
    return len(re.findall(r"[^\W_]+(?:[-’'][^\W_]+)*", text, re.UNICODE))


class ReadingVerifier(Protocol):
    def verify(self, draft: EssayDraft, material: dict) -> dict: ...


class SourceValidationError(Problem):
    """A received draft failed a local check. Reasons contain no model text."""
    def __init__(self, reason, code="reading_invalid"):
        super().__init__(code, validation_reason=reason)


class SourceVerifier:
    def verify(self, draft, material):
        chunks = {str(c["id"]): c["content"] for c in material["chunks"]}
        context = {str(c["id"]): c["version"] for c in material["context"]}
        for paragraph in draft.paragraphs:
            if any(str(i) not in chunks for i in paragraph.sources):
                raise SourceValidationError("source_id")
        quoted = 0
        for note in draft.notes:
            if not 0 <= note.paragraph < len(draft.paragraphs):
                raise SourceValidationError("paragraph")
            if note.provenance != NOTE_PROVENANCE[note.kind]:
                raise SourceValidationError("provenance")
            source = chunks.get(str(note.chunk_id)) if note.chunk_id else None
            if note.chunk_id and source is None:
                raise SourceValidationError("source_id")
            if note.quote and (not source or note.quote not in source) or note.translation and not note.quote:
                raise SourceValidationError("quote")
            if note.kind != "external" and not source:
                raise SourceValidationError("source_required")
            if note.kind == "personal":
                if not note.context_id or str(note.context_id) not in context:
                    raise SourceValidationError("portrait_link")
                if context[str(note.context_id)] != note.context_version:
                    raise SourceValidationError("portrait_version")
            elif note.context_id:
                raise SourceValidationError("portrait_link")
            elif note.context_version is not None:
                raise SourceValidationError("portrait_version")
            quoted += len(note.quote or "")
        if quoted > 1200:
            raise SourceValidationError("quote_limit")
        count = word_count(" ".join(p.text for p in draft.paragraphs))
        low, high = WORD_RANGES[material["settings"]["pages"]]
        short = material["source_words"] < low
        if count > high or count < low and not short:
            raise SourceValidationError("length", "reading_length")
        return {"words": count, "short_source": count < low and short, "range": [low, high]}
