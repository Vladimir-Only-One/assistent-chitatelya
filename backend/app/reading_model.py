import re
from typing import Protocol

from .errors import Problem
from .reading_contracts import EssayDraft, WORD_RANGES
from .reading_verify import word_count
from .work_adapters import CONCEPTS, ALIASES


class ReadingGenerator(Protocol):
    def generate(self, material: dict, revision: int) -> EssayDraft: ...


class FixtureReading:
    """Deterministic, deliberately limited reading of the local test corpus."""

    def generate(self, material, revision):
        chunks = material["chunks"]
        low, _ = WORD_RANGES[material["settings"]["pages"]]
        genre = material["genre"]
        goal_terms = set(re.findall(r"[^\W\d_]{5,}", material["settings"]["goal"].casefold()))
        context_terms = {word[:5] for item in material["context"]
                         for word in re.findall(r"[^\W\d_]{5,}", item["content"].casefold())}
        depth = material["settings"]["mode"]
        paragraphs, notes = [], []
        patterns = (
            "В этом фрагменте внимание сосредоточено на понятиях «{topics}». Их соседство задаёт направление чтения. "
            "Полезно проследить, как эти понятия связаны с происходящим и какие детали помогают понять их роль.",
            "Следующий смысловой акцент связан с темами «{topics}». При сопоставлении фрагментов важно учитывать порядок изложения. "
            "Так можно проверить, сохраняется ли прежний акцент или автор переносит внимание на другую сторону материала.",
            "Здесь снова появляются смысловые опоры «{topics}». Их значение стоит рассматривать в пределах самого текста. "
            "Связь с более ранними фрагментами можно проверить по указанному источнику, сохраняя различие между наблюдением и толкованием.",
        )
        previous_end = {}
        count = 0
        used_facts = set()
        model = material.get("work_model") or {}
        themes = [theme[:80] for theme in model.get("themes", [])[:3]]
        for chunk in chunks:
            section = chunk["section_id"]
            start = max(0, previous_end.get(section, 0) - chunk["start_char"])
            content = chunk["content"][start:]
            previous_end[section] = chunk["end_char"]
            # Use successive portions of the source as separate anchors for the local reading.
            span = 180 if revision else 300
            portions = [content[i:i + span] for i in range(0, len(content), span)]
            for portion in portions:
                tokens = re.findall(r"[^\W\d_]+", portion.casefold())
                if not tokens:
                    continue
                def relevance(term):
                    return (int(term[:5] in context_terms) * (2 if depth == "deep" else 1)
                            + int(term in goal_terms))
                ranked = sorted(dict.fromkeys(tokens), key=lambda t: -relevance(t))
                ids = list(dict.fromkeys(ALIASES[t] for t in ranked if t in ALIASES))[:3]
                keywords = [t for t in ranked if len(t) >= 5][:3]
                topics = ", ".join(CONCEPTS[int(i)][0] for i in ids) if ids else ", ".join(keywords)
                if not topics:
                    continue
                text = patterns[len(paragraphs) % len(patterns)].format(topics=topics)
                lowered = portion.casefold()
                facts = (
                    (("маяк", "стоя"), "Маяк обозначает место действия."),
                    (("хранител", "заж", "фонар"), "Хранитель зажигает фонарь."),
                    (("капитан", "увид", "свет"), "Капитану становится виден свет."),
                    (("корабл", "вернул"), "Корабль возвращается, продолжая последовательность событий."),
                    (("lighthouse", "stood"), "Маяк обозначает место действия."),
                    (("keeper", "lit", "lantern"), "Хранитель зажигает фонарь."),
                    (("ship", "returned"), "Корабль возвращается, продолжая последовательность событий."),
                )
                source_sentences = re.split(r"(?<=[.!?])\s+|\n+", lowered)
                matched = sorted((lowered.find(part), sentence) for part in source_sentences
                                 if not any(marker in " " + part + " " for marker in (" не ", " not ", " если ", " never "))
                                 for terms, sentence in facts
                                 if all(term in part for term in terms) and sentence not in used_facts)
                if matched and genre == "fiction":
                    sentences = list(dict.fromkeys(sentence for _, sentence in matched))
                    used_facts.update(sentences)
                    text = " ".join(sentences)
                    if "Хранитель зажигает фонарь." in sentences and "Капитану становится виден свет." in sentences:
                        text += " Свет связывает действия хранителя с тем, что замечает капитан."
                if goal_terms.intersection(tokens):
                    text = "Выбранная цель чтения помогает выделить этот смысловой акцент. " + text
                if genre != "fiction":
                    text = text.replace("с происходящим", "с ходом рассуждения")
                if not paragraphs and not (matched and genre == "fiction"):
                    intro = ("В модели произведения выделены темы: " + ", ".join(themes) + ". " if themes else
                             "Чтение начинается с последовательного рассмотрения частей произведения. ")
                    text = intro + text
                paragraphs.append({"text": text, "sources": [chunk["id"]]})
                count += word_count(text)
                if count >= low or len(paragraphs) >= 60 or material["source_words"] < low and len(paragraphs) >= 2:
                    break
            if count >= low or len(paragraphs) >= 60 or material["source_words"] < low and len(paragraphs) >= 2:
                break
        if not paragraphs:
            raise Problem("reading_invalid")
        by_id = {chunk["id"]: chunk for chunk in chunks}
        for i, paragraph in enumerate(paragraphs[:4]):
            chunk = by_id[paragraph["sources"][0]]
            quote = chunk["content"].strip().split("\n")[-1][:160].strip()
            if not quote:
                continue
            notes.append(dict(paragraph=i, kind="meaning", text="Фрагмент служит опорой для этого смыслового акцента.",
                              chunk_id=chunk["id"], quote=quote, translation=None, context_id=None,
                              context_version=None, provenance="book"))
        notes.append(dict(paragraph=0, kind="interpretation", text="Связь между акцентами является возможным прочтением.",
                          chunk_id=chunks[0]["id"], quote=None, translation=None, context_id=None,
                          context_version=None, provenance="interpretation"))
        notes.append(dict(paragraph=0, kind="question", text="Какой из этих акцентов кажется вам наиболее важным для дальнейшего чтения?",
                          chunk_id=chunks[0]["id"], quote=None, translation=None, context_id=None,
                          context_version=None, provenance="reflection"))
        context = material["context"]
        for item in context:
            terms = set(re.findall(r"[^\W\d_]{5,}", item["content"].casefold()))
            index = max(range(len(paragraphs)), key=lambda i: len(terms & set(
                re.findall(r"[^\W\d_]{5,}", paragraphs[i]["text"].casefold()))))
            status = ("неподтверждённая гипотеза" if item["origin"] == "hypothesis" and item["confirmation"] != "confirmed"
                      else "подтверждённая гипотеза" if item["origin"] == "hypothesis" else "выбранное наблюдение"
                      if item["origin"] == "observation" else "прямое высказывание")
            notes.append(dict(paragraph=index, kind="personal",
                              text="Возможная связь этого смыслового акцента с выбранным элементом портрета: «" +
                                   item["content"][:350] + "» (" + status + "). Это предположение о значимости, которое можно проверить самостоятельно.",
                              chunk_id=paragraphs[index]["sources"][0], quote=None, translation=None, context_id=item["id"],
                              context_version=item["version"], provenance="portrait"))
        if material["settings"]["mode"] == "deep" and len(chunks) > 1:
            notes.append(dict(paragraph=0, kind="alternative", text="Возможен и другой акцент при сопоставлении соседних фрагментов.",
                              chunk_id=chunks[1]["id"], quote=None, translation=None, context_id=None,
                              context_version=None, provenance="interpretation"))
        notes.append(dict(paragraph=0, kind="external", text="Внешние сведения не проверялись. Дополнительный контекст ограничен текстом книги.",
                          chunk_id=None, quote=None, translation=None, context_id=None,
                          context_version=None, provenance="unverified"))
        return EssayDraft.model_validate(dict(paragraphs=paragraphs, notes=notes, limitations=[
            "Локальный тестовый генератор использует ограниченные шаблоны и словарь. "
            "Содержательную интерпретацию необходимо проверить вручную."]))


def generator(settings) -> ReadingGenerator:
    if settings.reading_provider != "fixture":
        raise Problem("reading_invalid")
    return FixtureReading()
