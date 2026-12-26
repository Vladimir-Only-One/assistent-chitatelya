"""Deterministic reading of the exact selected synthetic excerpts."""
from .reading_contracts import EssayDraft


class FixtureReading:
    def generate(self, material, revision):
        paragraphs, notes = [], []
        reflections = (
            "Эта деталь задаёт исходную точку эпизода. Её значение можно сопоставить с выбранной целью чтения.",
            "Здесь важно различать наблюдаемое действие и возможное объяснение решения. Сам фрагмент даёт опору для сравнения.",
            "Запись события позволяет проверить порядок действий. Причины решения следует рассматривать отдельно от его описания.",
        )
        for chunk in material["chunks"]:
            for text in chunk["content"].splitlines():
                index = len(paragraphs)
                paragraphs.append({"text": text + " " + reflections[index % len(reflections)],
                                   "sources": [chunk["id"]]})
                notes.append({"paragraph": index, "kind": "meaning", "text": "Наблюдаемая деталь служит опорой абзаца.",
                              "chunk_id": chunk["id"], "quote": text[:240], "translation": None,
                              "context_id": None, "context_version": None, "provenance": "book"})
        first = paragraphs[0]["sources"][0]
        notes.extend([
            {"paragraph": 0, "kind": "interpretation", "text": "Связь детали с целью чтения остаётся возможной интерпретацией.",
             "chunk_id": first, "quote": None, "translation": None, "context_id": None,
             "context_version": None, "provenance": "interpretation"},
            {"paragraph": 0, "kind": "question", "text": "Какая деталь лучше всего помогает проверить выбранное прочтение?",
             "chunk_id": first, "quote": None, "translation": None, "context_id": None,
             "context_version": None, "provenance": "reflection"},
        ])
        for item in material["context"]:
            notes.append({"paragraph": 0, "kind": "personal",
                          "text": "Возможная связь с выбранным контекстом: «" + item["content"] +
                                  "». Значимость этого акцента остаётся предположением.",
                          "chunk_id": first, "quote": None, "translation": None, "context_id": item["id"],
                          "context_version": item["version"], "provenance": "portrait"})
        return EssayDraft.model_validate({"paragraphs": paragraphs, "notes": notes,
            "limitations": ["Локальное тестовое чтение ограничено выбранными фрагментами."]})
