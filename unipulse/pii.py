"""Маскирование персональных данных до любой обработки (LLM, эмбеддинги, UI).

Порядок: сначала регулярки (email, телефон, документы, группа) — они точнее, затем Natasha PER → <ФИО>.
Номера аудиторий («2-424», «ауд. 305»), время («13:00») и даты не трогаем: они нужны location.py.

Плейсхолдеры: <ФИО> <ТЕЛЕФОН> <EMAIL> <ЗАЧЁТКА> <ГРУППА> <ДОКУМЕНТ>

Самопроверка:  .venv/bin/python -m unipulse.pii
"""
from __future__ import annotations

import re
from functools import lru_cache

PLACEHOLDERS = ("<ФИО>", "<ТЕЛЕФОН>", "<EMAIL>", "<ЗАЧЁТКА>", "<ГРУППА>", "<ДОКУМЕНТ>")

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.U)
# +7 / 8 и 10 цифр с любыми разделителями; отдельно — «тел. 22-33-44» (городской)
PHONE = re.compile(r"(?<![\w])(?:\+7|8)[\s(\-]*\d{3}[\s)\-]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}(?!\d)")
PHONE_CTX = re.compile(r"(?i)(тел(?:ефон)?\.?|моб(?:ильный)?\.?|номер телефона)\s*:?\s*[+\d][\d\s()\-]{4,}\d")
GRADEBOOK = re.compile(
    r"(?i)((?:зач[её]тн\w*\s+книжк\w*|зач[её]тк\w*|студенческ\w*(?:\s+билет\w*)?|студ\.?\s*билет\w*)"
    r"\s*(?:№|n|номер|#)?\s*:?\s*)\d{4,}")
DOCUMENT = re.compile(
    r"(?i)(?:паспорт\w*\s*(?:№|серия)?\s*:?\s*\d{2}\s?\d{2}\s*(?:№|номер)?\s*\d{6}"
    r"|снилс\w*\s*:?\s*\d{3}-?\d{3}-?\d{3}[\s-]?\d{2}"
    r"|инн\s*:?\s*\d{10,12})")
# Учебная группа: 1–4 заглавные кириллические буквы, дефис, 2–3 цифры, опц. буква/подгруппа (ИВТ-22, ПИ-23, ЭК-21-1)
GROUP = re.compile(r"(?<![\w-])[А-ЯЁ]{1,4}-\d{2,3}(?:-\d)?[а-яА-Я]?(?![\w-])")
# ФИО после явных маркеров — подстраховка, если Natasha не узнала (строчные буквы, редкие имена)
NAME_AFTER_MARKER = re.compile(
    r"((?i:студент|студентка|меня зовут|с уважением,?|подпись:?|фио:?)\s+(?:(?i:группы)\s+<ГРУППА>\s+)?)"
    r"([А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){1,2})")


@lru_cache(maxsize=1)
def _natasha():
    from natasha import Doc, NewsEmbedding, NewsNERTagger, Segmenter
    emb = NewsEmbedding()
    return Segmenter(), NewsNERTagger(emb), Doc


def _mask_per(text: str) -> tuple[str, int]:
    segmenter, ner, Doc = _natasha()
    doc = Doc(text)
    doc.segment(segmenter)
    doc.tag_ner(ner)
    spans = [s for s in doc.spans if s.type == "PER" and _looks_like_name(text, s.start, s.stop)]
    for s in sorted(spans, key=lambda s: -s.start):
        text = text[:s.start] + "<ФИО>" + text[s.stop:]
    return text, len(spans)


SURNAME_END = re.compile(r"(?:ов|ова|ев|ева|ёв|ёва|ин|ина|ын|ына)$")


def _looks_like_name(text: str, start: int, stop: int) -> bool:
    """Отсев ложных PER от Natasha: она принимает за имя слово с опечаткой в начале фразы
    («Пчоему», «Продлите», «Скоьлзкое») и обрывки со строчной буквы («из сёл»)."""
    frag = text[start:stop]
    words = re.findall(r"[А-ЯЁа-яёA-Za-z-]+", frag)
    if "<" in frag or not words or not all(w[0].isupper() for w in words):
        return False
    if len(words) >= 2:
        return True
    at_sentence_start = re.search(r"(?:^|[.!?…]\s*|\n\s*)$", text[:start]) is not None
    return not at_sentence_start or bool(SURNAME_END.search(words[0].lower()))


def mask(text: str, use_ner: bool = True) -> tuple[str, dict]:
    """Возвращает (маскированный текст, {тип: количество})."""
    found = {}

    def sub(pattern, repl, s, key, keep_group=False):
        def f(m):
            found[key] = found.get(key, 0) + 1
            return (m.group(1) if keep_group else "") + repl
        return pattern.sub(f, s)

    t = text or ""
    t = sub(EMAIL, "<EMAIL>", t, "email")
    t = sub(DOCUMENT, "<ДОКУМЕНТ>", t, "document")
    t = sub(GRADEBOOK, "<ЗАЧЁТКА>", t, "gradebook", keep_group=True)
    t = sub(PHONE, "<ТЕЛЕФОН>", t, "phone")
    t = sub(PHONE_CTX, " <ТЕЛЕФОН>", t, "phone", keep_group=True)
    t = sub(GROUP, "<ГРУППА>", t, "group")
    if use_ner:
        t, n = _mask_per(t)
        if n:
            found["name"] = found.get("name", 0) + n
    t = sub(NAME_AFTER_MARKER, "<ФИО>", t, "name", keep_group=True)
    t = re.sub(r"(<ФИО>)(\s*,?\s*<ФИО>)+", r"\1", t)  # «<ФИО> <ФИО>» → одна метка
    return t, found


def mask_series(texts, use_ner: bool = True) -> list[str]:
    return [mask(x, use_ner)[0] for x in texts]


# ---------------------------------------------------------------- самопроверка


def _selfcheck():
    import csv
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / "scripts"))
    from generate_data import FAKE_NAMES, GROUPS

    leak_re = [EMAIL, PHONE, re.compile(r"\d{6}")]
    names = {w for n in FAKE_NAMES for w in n.split()}
    total = leaks = changed_clean = 0
    for split in ("dev", "test"):
        gold = {r["id"]: r for r in csv.DictReader(open(root / f"data/appeals_{split}_gold.csv", encoding="utf-8"))}
        for r in csv.DictReader(open(root / f"data/appeals_{split}.csv", encoding="utf-8")):
            m, _ = mask(r["text"])
            if "pii" in gold[r["id"]]["tricky"]:
                total += 1
                bad = [p.pattern[:20] for p in leak_re if p.search(m)]
                bad += [w for w in names if w in m] + [g for g in GROUPS if g in m]
                if bad:
                    leaks += 1
                    print(f"УТЕЧКА {r['id']}: {m}  ← {bad}")
            elif m != r["text"]:
                changed_clean += 1
                print(f"изменено без ПДн {r['id']}: {r['text']!r} → {m!r}")
    print(f"\nобращений с ПДн: {total}, утечек: {leaks}; изменено обращений без ПДн: {changed_clean}")
    for s in ["Сломана парта в ауд. 2-424, звонить 8 (928) 123-45-67", "Пары в 13:00 и 14:30 в корпусе 3-305",
              "петров илья, студент ивт-22, студенческий билет 1234567", "Меня зовут Зарема Алиева, СНИЛС 123-456-789 01"]:
        print(f"  {s!r} → {mask(s)[0]!r}")
    return leaks


if __name__ == "__main__":
    raise SystemExit(1 if _selfcheck() else 0)
