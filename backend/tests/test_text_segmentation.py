import pytest

from app.text_segmentation import BoundaryError, sentence_excerpt, split_text


@pytest.mark.parametrize("overlap", [0, 25])
def test_slices_have_exact_offsets_and_sentence_boundaries(overlap):
    source = ("Маяк 🌊 светит. Путники ждут утра.\n\n" * 25) + "Конец."
    parts = list(split_text(source, 100, overlap))
    assert parts[0][0] == 0
    assert parts[-1][1] == len(source)
    for start, end, content in parts:
        assert content == source[start:end]
        assert end - start <= 100
        assert start == 0 or source[start - 1].isspace()
        assert end == len(source) or source[end - 1].isspace()
    for left, right in zip(parts, parts[1:]):
        assert left[0] < right[0] <= left[1] < right[1]
    assert parts == list(split_text(source, 100, overlap))


def test_prefers_paragraphs():
    source = "Первая мысль.\n\nВторая мысль. Третья мысль."
    parts = list(split_text(source, 30, 0))
    assert parts[0][2] == "Первая мысль.\n\n"
    assert "".join(p[2] for p in parts) == source


def test_long_sentence_is_rejected_without_cutting_word():
    with pytest.raises(BoundaryError):
        list(split_text("неразрывный " * 20 + "конец.", 50, 0))


def test_abbreviations_and_initials_are_not_sentence_boundaries():
    source = "В 2020 г. А. С. Петров приехал. Потом уехал."
    parts = list(split_text(source, 35, 0))
    assert parts[0][2] == "В 2020 г. А. С. Петров приехал. "


def test_quotes_and_decimal_numbers():
    source = "«Это верно!» Затем 3.14 метра. Конец."
    parts = list(split_text(source, 20, 0))
    assert "".join(p[2] for p in parts) == source
    assert parts[0][2] == "«Это верно!» "


@pytest.mark.parametrize("size,overlap", [(0, 0), (10, -1), (10, 10)])
def test_invalid_limits(size, overlap):
    with pytest.raises(ValueError):
        list(split_text("Текст.", size, overlap))


def test_empty_and_short():
    assert list(split_text("   ", 10, 0)) == []
    assert list(split_text("Маяк.", 10, 0)) == [(0, 5, "Маяк.")]


def test_fixture_quotes_are_complete_exact_sentences():
    from app.work_adapters import FixtureAnalyzer
    source = ("Очень длинное предложение " * 20) + ". «Маяк светит!» Дальше темно."
    quote = sentence_excerpt(source)
    assert quote == "«Маяк светит!»" and quote in source
    analysis = FixtureAnalyzer().analyze({"id": "00000000-0000-0000-0000-000000000001", "content": source}, [], "fiction")
    assert analysis.claims[0].quote == quote
    assert analysis.claims[0].text == quote
    assert sentence_excerpt("Длинное слово " * 30) is None
