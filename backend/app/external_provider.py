from decimal import Decimal


class FixtureExternalSearch:
    name = "fixture"

    def estimate(self, query):
        return Decimal("0")

    def search(self, query):
        if "ошибка" in query.casefold():
            raise RuntimeError("Fixture failure")
        if "пусто" in query.casefold():
            return []
        return [
            {"title": "Вымышленный справочник о выборе", "author": "Тестовый редактор",
             "url": "https://example.org/reader-fixture/choice",
             "excerpt": "В этом вымышленном материале выбор рассматривается в связи с обстоятельствами.",
             "limitations": "Учебный пример. Адрес и автор не подтверждают существование публикации.", "fixture": True},
            {"title": "Вымышленная заметка об аргументах", "author": None,
             "url": "https://example.org/reader-fixture/arguments",
             "excerpt": "Вымышленная заметка предлагает различать тезис и его основания.",
             "limitations": "Локальный тестовый материал. Внешняя страница не загружалась.", "fixture": True},
        ]
