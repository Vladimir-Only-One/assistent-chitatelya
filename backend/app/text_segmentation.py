"""Split source text at paragraph or conservative sentence boundaries."""
import re
from bisect import bisect_left, bisect_right


class BoundaryError(ValueError):
    """A sentence or whitespace run exceeds the allowed chunk size."""


_PARAGRAPH = re.compile(r"(?:\r?\n)[ \t]*(?:\r?\n)[\s]*")
_SENTENCE = re.compile(r"""([.!?…]+[»”’"'\)\]]*)(\s+)""")
_ABBREVIATION = re.compile(
    r"(?:\b(?:т|д|п|е|г|гг|г-н|стр|рис|см|им|напр|руб|др|пр|ст|проф|д-р|mr|mrs|dr|etc)|\b[А-ЯA-ZЁ])\.$",
    re.IGNORECASE,
)


def _boundaries(text):
    paragraphs = {m.end() for m in _PARAGRAPH.finditer(text)}
    sentences = set()
    for match in _SENTENCE.finditer(text):
        prefix = text[max(0, match.start() - 12):match.start() + 1]
        if match.group(1).startswith(".") and _ABBREVIATION.search(prefix):
            continue
        sentences.add(match.end())
    return sorted(paragraphs), sorted(paragraphs | sentences)


def sentence_excerpt(text, limit=240):
    """Return an exact complete sentence, or a short whole source, without truncation."""
    text = text.strip()
    start = 0
    for match in _SENTENCE.finditer(text + " "):
        prefix = text[max(0, match.start() - 12):match.start() + 1]
        if match.group(1).startswith(".") and _ABBREVIATION.search(prefix):
            continue
        end = min(match.end(), len(text))
        candidate = text[start:end].strip()
        if candidate and len(candidate) <= limit:
            return candidate
        start = end
    return text if text and len(text) <= limit else None


def split_text(text, size, overlap):
    """Yield exact source slices. Overlap starts only at a known boundary.

    An overlong sentence is rejected rather than split or silently truncated.
    """
    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError("Invalid size or overlap")
    if not text.strip():
        return
    paragraphs, boundaries = _boundaries(text)
    start = 0
    covered = 0
    while start < len(text):
        limit = min(start + size, len(text))
        if limit == len(text):
            end = limit
        else:
            p = bisect_right(paragraphs, limit) - 1
            s = bisect_right(boundaries, limit) - 1
            end = paragraphs[p] if p >= 0 and paragraphs[p] > covered else 0
            if not end:
                end = boundaries[s] if s >= 0 and boundaries[s] > covered else 0
            if not end:
                if start < covered:
                    start = covered
                    continue
                raise BoundaryError("Sentence exceeds chunk limit")
        if text[start:end].strip():
            yield start, end, text[start:end]
        covered = end
        if end == len(text):
            break
        # Select a boundary inside the overlap window, or use no overlap.
        index = bisect_left(boundaries, max(start + 1, end - overlap))
        candidate = boundaries[index] if index < len(boundaries) else end
        if candidate <= start or candidate >= end:
            start = end
        else:
            start = candidate
