import re
from typing import Protocol

from .errors import Problem
from .reading_contracts import EssayDraft, WORD_RANGES


def word_count(text):
    return len(re.findall(r"[^\W_]+(?:[-’'][^\W_]+)*", text, re.UNICODE))


class ReadingVerifier(Protocol):
    def verify(self, draft: EssayDraft, material: dict) -> dict: ...


class SourceVerifier:
    def verify(self, draft, material):
        chunks = {str(c["id"]): c["content"] for c in material["chunks"]}
        context = {str(c["id"]): c["version"] for c in material["context"]}
        for paragraph in draft.paragraphs:
            if any(str(i) not in chunks for i in paragraph.sources):
                raise Problem("reading_invalid")
        quoted = 0
        provenance = {"meaning": "book", "interpretation": "interpretation", "personal": "portrait",
                      "alternative": "interpretation", "external": "unverified", "question": "reflection"}
        for note in draft.notes:
            if note.paragraph >= len(draft.paragraphs) or note.provenance != provenance[note.kind]:
                raise Problem("reading_invalid")
            source = chunks.get(str(note.chunk_id)) if note.chunk_id else None
            if (note.chunk_id and source is None) or (note.quote and (not source or note.quote not in source)):
                raise Problem("reading_invalid")
            if note.kind != "external" and not source or note.translation and not note.quote:
                raise Problem("reading_invalid")
            if note.kind == "personal":
                if not note.context_id or context.get(str(note.context_id)) != note.context_version:
                    raise Problem("reading_invalid")
            elif note.context_id or note.context_version:
                raise Problem("reading_invalid")
            quoted += len(note.quote or "")
        if quoted > 1200:
            raise Problem("reading_invalid")
        count = word_count(" ".join(p.text for p in draft.paragraphs))
        low, high = WORD_RANGES[material["settings"]["pages"]]
        short = material["source_words"] < low
        if count > high or count < low and not short:
            raise Problem("reading_length")
        return {"words": count, "short_source": count < low and short, "range": [low, high]}
