"""Reproducible local retrieval experiment on an invented corpus."""
import json
import sys
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.work_adapters import FixtureEmbeddings
from app.work_analysis import split_text

CORPUS = [
    ("Маяк", "На берегу стоял маяк. Его свет помогал кораблям найти дорогу. "
     "Хранитель проверял фонарь перед наступлением темноты. "),
    ("Буря", "Буря подняла волны на море. Капитан приказал кораблю убрать паруса. "
     "Команда закрепила груз и переждала шторм. "),
    ("Свобода", "Свобода требует справедливости. Совет обсуждал справедливость общего правила. "
     "Каждый участник мог возразить и объяснить своё решение. "),
    ("Знание", "Знание начинается с вопроса о причине. Ученики проверяли причину опытным путём. "
     "Наблюдения помогали отличить знание от предположения. "),
]
QUERIES = [
    ("lighthouse lantern", 0), ("свет маяка", 0),
    ("storm captain ship", 1), ("шторм на море", 1),
    ("justice liberty", 2), ("свобода и справедливость", 2),
    ("knowledge cause", 3), ("причина и знание", 3),
]


def main():
    embedder = FixtureEmbeddings(64)
    for size in (800, 1400):
        started = perf_counter()
        chunks = [(i, text, embedder.embed(text)) for i, (_, paragraph) in enumerate(CORPUS)
                  for _, _, text in split_text((paragraph + "\n\n") * 18, size, size // 8)]
        indexed = perf_counter()
        results = []
        for query, expected in QUERIES:
            vector = embedder.embed(query)
            best = max(chunks, key=lambda row: sum(a * b for a, b in zip(vector, row[2])))
            results.append({"query": query, "correct": best[0] == expected, "source": CORPUS[best[0]][0]})
        print(json.dumps({"size": size, "overlap": size // 8, "dimensions": 64, "chunks": len(chunks),
                          "hit_at_1": f"{sum(r['correct'] for r in results)}/{len(results)}",
                          "index_ms": round((indexed - started) * 1000, 2),
                          "search_ms": round((perf_counter() - indexed) * 1000, 2),
                          "results": results}, ensure_ascii=False))


if __name__ == "__main__":
    main()
