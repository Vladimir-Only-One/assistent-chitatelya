from app.books import page_end
from test_library import process_next, upload


def test_page_end_keeps_words_and_unicode_intact():
    text = "Маяк 🌊 светит над рекой. Путники ждут утра."
    end = page_end(text, 13)
    assert text[:end] == "Маяк 🌊 "
    assert page_end("длинноеслово", 3) is None
    assert page_end("Коротко.", 20) == 8


def test_library_pages_preserve_text_and_exact_source_slices(client, db):
    source = ("Маяк 🌊 светит над рекой. Путники ждут утра. " * 400) + "Конец."
    response = upload(client, "book.txt", source.encode())
    assert response.status_code == 200
    process_next(db)
    book = client.get("/api/books/" + response.json()["book"]["id"]).json()
    section = book["sections"][0]["id"]
    path = f"/api/books/{book['id']}/sections/{section}"
    original = client.get(path, params={"limit": 30000}).json()["content"]
    offset, pages = 0, []
    while offset < len(original):
        result = client.get(path, params={"offset": offset, "limit": 113, "page": "true"})
        assert result.status_code == 200, result.text
        page = result.json()
        assert page["offset"] == offset
        assert page["content"] and (offset + len(page["content"]) == len(original) or page["content"][-1].isspace())
        pages.append(page["content"])
        offset += len(page["content"])
    assert "".join(pages) == original
    aligned = client.get(path, params={"offset": 2, "limit": 30, "page": "true"}).json()
    assert aligned["offset"] == 0
    exact = client.get(path, params={"offset": 2, "limit": 3}).json()
    assert exact["offset"] == 2 and exact["content"] == original[2:5]
