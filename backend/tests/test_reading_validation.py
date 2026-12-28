from uuid import uuid4

import pytest

from app.full_reading import InvalidReadingOutput, quote_options, validate_brief
from app.full_reading_transport import request


def example():
    source_id = str(uuid4())
    text = "Первое предложение. Второе предложение."
    options = quote_options(text)
    inp = {"source": {"id": source_id, "text": text}, "quote_options": options}
    output = {"summary": "Краткий вывод.", "claims": [
        {"chunk_id": source_id, "quote": options[0], "text": "Подтверждение."}]}
    return inp, output, [{"id": source_id, "content": text}]


def test_options_are_exact_and_schema_is_scoped():
    inp, output, chunks = example()
    props = request("part", inp)["format"]["schema"]["$defs"]["Claim"]["properties"]
    assert props["chunk_id"]["enum"] == [inp["source"]["id"]]
    assert props["quote"]["enum"] == inp["quote_options"]
    assert all(q in chunks[0]["content"] for q in inp["quote_options"])
    assert validate_brief(output, "part", inp, chunks).claims


@pytest.mark.parametrize("reason", ["schema", "source_id", "quote"])
def test_rejection_has_safe_reason(reason):
    inp, output, chunks = example()
    if reason == "schema":
        output["claims"][0]["chunk_id"] = "invalid"
    elif reason == "source_id":
        output["claims"][0]["chunk_id"] = str(uuid4())
    else:
        output["claims"][0]["quote"] = "Invented quote"
    with pytest.raises(InvalidReadingOutput) as exc:
        validate_brief(output, "part", inp, chunks)
    assert exc.value.details == {"validation_reason": reason}


def test_merge_keeps_source_quote_pairs():
    inp, output, chunks = example()
    other = str(uuid4())
    child = {"claims": [{"chunk_id": other, "quote": "Другой текст.", "text": "Вывод."}]}
    merge = {"children": [output, child]}
    chunks.append({"id": other, "content": "Другой текст."})
    output["claims"][0]["quote"] = "Другой текст."
    with pytest.raises(InvalidReadingOutput) as exc:
        validate_brief(output, "merge", merge, chunks)
    assert exc.value.details["validation_reason"] == "quote"


def test_options_never_cut_words_or_exceed_limits():
    text = "слово " * 60 + "конец."
    options = quote_options(text)
    assert options and all(q in text and len(q) <= 100 and len(q.encode()) <= 200 for q in options)
    assert all(q.split()[-1] in ("слово", "конец.") for q in options)
