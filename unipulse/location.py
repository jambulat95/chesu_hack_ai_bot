"""Извлечение места: корпус / аудитория / общежитие / библиотека / столовая из полей CSV и текста.

Поля CSV приоритетнее текста. Канонические названия «зданий» (building):
  «Корпус N», «Общежитие №N», «Научная библиотека», «Столовая (корпус N)»
Пустая строка = место неизвестно (не «нет места», а «не сказано»): группировка тогда не применяет запрет.

extract(text, building_field, room_field) → Location
strip_location(text, loc) → текст без фраз о месте (для эмбеддингов, T04)

Оценка на dev (эталон — колонки loc_building / loc_room в gold):
  .venv/bin/python -m unipulse.location [--split dev] [--errors]
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------- словари

ORDINALS = {
    1: ["перв", "главн"], 2: ["втор"], 3: ["трет"], 4: ["четв[её]рт"], 5: ["пят"], 6: ["шест"],
    7: ["седьм"], 8: ["восьм"], 9: ["девят"],
}
ORD_ENDINGS = r"(?:ый|ой|ий|ом|ем|ого|его|ому|ему|ым|им|ая|ья|ье|ьем|ьего|ьему|ьим|ьем)"
_ORD_FORMS = {}  # слово → номер (для поиска с опечаткой)
for n, stems in ORDINALS.items():
    for st in stems:
        for e in ["ый", "ой", "ий", "ом", "ем", "ого", "его", "ому", "ему", "ым", "им", "ьем", "ьего", "ьему", "ий", "ьим"]:
            w = re.sub(r"\[[^\]]*\]", "ё", st) + e
            _ORD_FORMS[w] = n
            _ORD_FORMS[w.replace("ё", "е")] = n
ORD_RE = "|".join(f"(?P<o{n}>{'|'.join(s + ORD_ENDINGS for s in stems)})" for n, stems in ORDINALS.items())

CORP = r"корп(?:ус\w*|\.|(?=\s*\d))"  # корпус, корпусе, корпуса, корп., корп 3
NUM_B = r"(?P<b>[1-9])"
ROOM = r"(?P<r>[1-9]\d{2}[а-яa-z]?)"
UNITS = r"(?:руб|р\.|₽|метр|м\b|км|раз|час|мин|сек|год|лет|челов|студент|%|шт|гр|кг|мл|рубл|ошиб)"

# Порядок важен: сначала составные («ауд. 3-305», «столовая корпуса 1»), потом простые.
PATTERNS = [
    # Столовая с указанием корпуса
    ("canteen", re.compile(
        rf"(?i)столов\w*\s+(?:в\s+|во\s+)?(?:(?:{ORD_RE})\s+{CORP}|{CORP}\s*№?\s*{NUM_B}|(?P<b2>[1-9])(?:-?[гм]?о)?\s+{CORP})")),
    # Общежитие №N / номер N / во втором общежитии
    ("dorm", re.compile(rf"(?i)(?:общежити\w*|общаг\w*)\s*(?:№|номер|n|#)\s*(?P<d>[1-9])")),
    ("dorm", re.compile(rf"(?i)(?:{ORD_RE})\s+(?:общежити\w*|общаг\w*)")),
    # Библиотека как место («в библиотеке», «в читальном зале», «в читалке»)
    ("library", re.compile(r"(?i)\bв(?:о)?\s+(?:научн\w+\s+)?(?:библиотек[еи]\b|читальн\w+\s+зал\w*|читалк\w*)")),
    # «ауд. 3-305», «3-305»
    ("b_room", re.compile(rf"(?i)(?<![\d\-+/.:])(?P<b>[1-9])\s?-\s?(?P<r>[1-9]\d{{2}})(?![\d\-:])")),
    # Корпус: «в корпусе 3», «корп. 3», «корпус №3»
    ("building", re.compile(rf"(?i)\b{CORP}\s*№?\s*{NUM_B}(?!\d)")),
    # «в 3 корпусе», «3-й корпус», «3-го корпуса»
    ("building", re.compile(rf"(?i)(?<![\d\-]){NUM_B}(?:\s*-?\s*(?:й|го|м|ом|ий|ого))?\s+{CORP}")),
    # «в третьем корпусе», «главный корпус»
    ("building", re.compile(rf"(?i)\b(?:{ORD_RE})\s+{CORP}")),
    # Аудитория с маркером: «ауд. 305», «аудитории 305», «кабинет 305», «компьютерном классе 305», «комнате 214»
    ("room", re.compile(
        rf"(?i)\b(?:ауд\w*\.?|каб\w*\.?|кб\.?|класс\w*|комнат\w*|помещени\w*)\s*№?\s*{ROOM}(?!\d)")),
    # «305 ауд.», «305-й аудитории»
    ("room", re.compile(rf"(?i)(?<![\d\-.:]){ROOM}(?:\s*-?\s*(?:й|я|ая|ой|ую|м|ом))?\s+(?:ауд\w*\.?|каб\w*\.?)")),
    # Голое «в 305» — только если дальше не единица измерения / время
    ("room", re.compile(rf"(?i)\bв(?:о)?\s+{ROOM}(?![\d:.,]\d)(?!\s*{UNITS})")),
]


@dataclass
class Location:
    building: str = ""          # каноническое название или ""
    room: str = ""              # номер аудитории/комнаты или ""
    building_src: str = ""      # field | text | ""
    room_src: str = ""
    kind: str = ""              # корпус | общежитие | библиотека | столовая | ""
    spans: list = field(default_factory=list)  # (start, end, замена) фраз о месте в тексте

    @property
    def known(self) -> bool:
        return bool(self.building or self.room)

    @property
    def room_key(self) -> str:
        """Ключ аудитории для запрета инцидентов: аудитория имеет смысл только вместе с корпусом."""
        return f"{self.building}/{self.room}" if self.room else ""

    def label(self) -> str:
        parts = [self.building or ("корпус не указан" if self.room else "")]
        if self.room:
            parts.append(f"ауд. {self.room}")
        return ", ".join(p for p in parts if p) or "место не указано"


def _ord_num(m: re.Match) -> int | None:
    for n in ORDINALS:
        if m.groupdict().get(f"o{n}"):
            return n
    return None


def _close(a: str, b: str) -> bool:
    """Расстояние Дамерау–Левенштейна ≤ 1 (опечатки вида «перовм», «трtьем»)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diff = [i for i in range(la) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        return len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]
    if la > lb:
        a, b = b, a
    for i in range(len(b)):
        if b[:i] + b[i + 1:] == a:
            return True
    return False


CORP_FORMS = ["корпус", "корпуса", "корпусе", "корпусу", "корпусом"]


def _fuzzy_building(text: str):
    """Одна опечатка: «в перовм корпусе», «в кропусе 3», «корпсуе 2», «3 копрусе»."""
    words = list(re.finditer(r"[А-Яа-яЁё]+|\d+", text))
    for i, m in enumerate(words):
        w = m.group(0).lower()
        if not any(_close(w, f) for f in CORP_FORMS):
            continue
        nxt = words[i + 1] if i + 1 < len(words) else None
        prv = words[i - 1] if i > 0 else None
        if nxt and re.fullmatch(r"[1-9]", nxt.group(0)) and text[m.end():nxt.start()].strip() in ("", "№"):
            return int(nxt.group(0)), (m.start(), nxt.end())
        if prv and re.fullmatch(r"[1-9]", prv.group(0)) and not text[prv.end():m.start()].strip(" -йгом"):
            return int(prv.group(0)), (prv.start(), m.end())
        if prv:
            pw = prv.group(0).lower()
            for form, n in _ORD_FORMS.items():
                if _close(pw, form):
                    return n, (prv.start(), m.end())
    return None


def normalize_building(value: str) -> str:
    """Значение поля «корпус» (или фраза) → каноническое название."""
    v = (value or "").strip()
    if not v:
        return ""
    if re.search(r"(?i)столов|буфет", v):
        m = re.search(r"[1-9]", v)
        n = m.group(0) if m else ("1" if re.search(r"(?i)главн", v) else "")
        return f"Столовая (корпус {n})" if n else v
    loc = _from_text(v, allow_bare_number=True)
    return loc.building or v  # незнакомое название оставляем как есть: это всё равно конкретное место


def _from_text(text: str, allow_bare_number: bool = False) -> Location:
    loc = Location()
    t = text or ""
    taken = []  # уже занятые фрагменты

    def free(span):
        return all(span[1] <= a or span[0] >= b for a, b in taken)

    for kind, rx in PATTERNS:
        for m in rx.finditer(t):
            if not free(m.span()):
                continue
            gd = m.groupdict()
            if kind == "canteen":
                nb = gd.get("b") or gd.get("b2")
                n = int(nb) if nb else _ord_num(m)
                if n and not loc.building:
                    loc.building, loc.kind = f"Столовая (корпус {n})", "столовая"
            elif kind == "dorm":
                n = int(gd["d"]) if gd.get("d") else _ord_num(m)
                if n and not loc.building:
                    loc.building, loc.kind = f"Общежитие №{n}", "общежитие"
            elif kind == "library":
                if not loc.building:
                    loc.building, loc.kind = "Научная библиотека", "библиотека"
            elif kind == "b_room":
                if not loc.building:
                    loc.building, loc.kind = f"Корпус {gd['b']}", "корпус"
                if not loc.room:
                    loc.room = gd["r"]
            elif kind == "building":
                n = int(gd["b"]) if gd.get("b") else _ord_num(m)
                if n and not loc.building:
                    loc.building, loc.kind = f"Корпус {n}", "корпус"
            elif kind == "room":
                if not loc.room:
                    loc.room = re.sub(r"\D", "", gd["r"])
            taken.append(m.span())
            # тип места («в столовой», «в общежитии», «в библиотеке») — смысл, его оставляем; номер вырезаем
            keep = {"canteen": "в столовой", "dorm": "в общежитии", "library": m.group(0)}.get(kind, "")
            loc.spans.append((*m.span(), keep))
    if not loc.building:
        fz = _fuzzy_building(t)
        if fz:
            loc.building, loc.kind = f"Корпус {fz[0]}", "корпус"
            loc.spans.append((*fz[1], ""))
    if allow_bare_number and not loc.building and re.fullmatch(r"\s*№?\s*[1-9]\s*", t):
        loc.building, loc.kind = f"Корпус {t.strip().lstrip('№').strip()}", "корпус"
    if loc.building or loc.room:
        if loc.building:
            loc.building_src = "text"
        if loc.room:
            loc.room_src = "text"
    return loc


def extract(text: str, building_field: str = "", room_field: str = "") -> Location:
    """Место обращения. Поля CSV приоритетнее текста; spans — всегда из текста (для вырезания)."""
    loc = _from_text(text)
    fb = normalize_building(building_field)
    if fb:
        loc.building, loc.building_src = fb, "field"
        loc.kind = ("общежитие" if fb.startswith("Общежитие") else "библиотека" if "библиотек" in fb.lower()
                    else "столовая" if fb.startswith("Столовая") else "корпус")
    fr = re.sub(r"\D", "", room_field or "")
    if fr:
        loc.room, loc.room_src = fr, "field"
    return loc


def strip_location(text: str, loc: Location) -> str:
    """Вырезает найденные фразы о месте (и висящий предлог «в»), чтобы эмбеддинг не цеплялся за номер.
    Интервалы считаются по исходному тексту и сливаются: «В 305 аудитории корпуса 3» — два куска, и висящая
    «аудитории» второго перекрывает первый (иначе смещения уезжали и резалось чужое слово: «не р|аботает»)."""
    cuts = []
    for a, b, keep in loc.spans:
        pre = text[:a]
        if keep.lower().startswith(("в ", "во ")):
            pre = re.sub(r"(?i)(?:\bв(?:о)?)\s*$", "", pre)  # «в столовой корпуса 1» → «в столовой»
        elif not keep:
            # «в ауд. 3-305»: шаблон b_room берёт только «3-305», маркер «ауд.» оставался висеть («проектор в ауд»)
            # и сближал любые тексты с этим хвостом (T17: проектор ↔ сеть в 305)
            pre = re.sub(r"(?i)(?:\b(?:ауд|каб|кб)\w*\.?|\bаудитори\w*|\bкабинет\w*)\s*№?\s*$", "", pre)
            pre = re.sub(r"(?i)(?:\bв(?:о)?|\bу|\bна)\s*$", "", pre)
        cuts.append([len(pre), b, keep])
    cuts.sort()
    merged = []
    for a, b, keep in cuts:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
            merged[-1][2] = merged[-1][2] or keep
        else:
            merged.append([a, b, keep])
    t, last = "", 0
    for a, b, keep in merged:
        t += text[last:a] + " " + keep + " "
        last = b
    t += text[last:]
    t = re.sub(r"\(\s*\)", "", t)
    t = re.sub(r"\s+([,.!?)])", r"\1", t)
    t = re.sub(r",\s*,", ",", t)
    return re.sub(r"\s{2,}", " ", t).strip()


# ---------------------------------------------------------------- оценка на dev


def _evaluate(split: str, show_errors: bool):
    import csv
    from pathlib import Path

    from unipulse.io import load_appeals
    from unipulse.pii import mask

    root = Path(__file__).resolve().parent.parent
    gold = {r["id"]: r for r in csv.DictReader(open(root / f"data/appeals_{split}_gold.csv", encoding="utf-8"))}
    df = load_appeals(root / f"data/appeals_{split}.csv")
    res = {"b": [0, 0, 0, 0], "r": [0, 0, 0, 0]}  # верно, неверно (оба есть), лишнее, пропуск
    errors = []
    for row in df.itertuples():
        text = mask(row.text)[0]
        loc = extract(text, row.building, row.room)
        g = gold[row.id]
        for key, p, t in (("b", loc.building, g["loc_building"]), ("r", loc.room, g["loc_room"])):
            if p and t and p == t:
                res[key][0] += 1
            elif p and t:
                res[key][1] += 1
            elif p and not t:
                res[key][2] += 1
            elif t and not p:
                res[key][3] += 1
            else:
                continue
            if not (p == t):
                errors.append(f"  {row.id} [{key}] pred={p or '—'} gold={t or '—'}  | {row.building}|{row.room}| {text[:90]}")
    for key, name in (("b", "Корпус/место"), ("r", "Аудитория")):
        ok, wrong, extra, miss = res[key]
        prec = ok / (ok + wrong + extra) if ok + wrong + extra else 0
        rec = ok / (ok + wrong + miss) if ok + wrong + miss else 0
        print(f"{name:13s} верно {ok:3d}  неверно {wrong:2d}  лишнее {extra:2d}  пропуск {miss:2d}   "
              f"P {100 * prec:5.1f}%  R {100 * rec:5.1f}%")
    if show_errors:
        print("\n".join(errors))


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--errors", action="store_true")
    a = ap.parse_args()
    _evaluate(a.split, a.errors)
