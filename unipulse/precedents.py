"""Поиск прецедентов (архив закрытых случаев) и регламентов для группы обращений.

  query  = центр эмбеддингов группы (тексты без места/ПДн или «суть» от LLM) — те же векторы, что для группировки
  поиск  = только прецеденты отдела группы (фильтр, а не бонус: чужой отдел — не прецедент)
  порог  = похожесть ниже THRESHOLD → «прецедентов не найдено» (честный ответ лучше натянутого)
  место  = запрет «учебный корпус ≠ общежитие» (как правило места в маршрутизаторе): место из текста группы вырезано,
           а в прецеденте осталось («Нет Wi-Fi в общежитии»), иначе сеть в корпусе 3 находит прецедент общежития
  регламент = регламент найденного прецедента; без прецедента — ближайший регламент отдела выше REG_THRESHOLD,
              иначе «регламент не найден» (не подставляем первый попавшийся: «сетевые инциденты» для принтера вводят
              в заблуждение; срок тогда назначает отдел)

Что ищем в прецеденте: «title. summary» — что случилось. Место и решение не эмбеддим: место — запрет, а не
признак похожести (как в группировке), решение — то, что мы хотим узнать.

Оценка: .venv/bin/python -m unipulse.precedents [--split dev] [--grid] [--errors]
  Разметка data/precedents_gold.csv — ручная (тема → допустимые прецеденты; пусто = прецедента нет,
  * = спорно, не оценивается). Группы для оценки — эталонные (gold), чтобы мерить именно поиск.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

import re

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

THRESHOLD = 0.62       # подобрано на dev (--grid: 15/15 верных, 16/18 честных «не найдено»); на test не подбираем
REG_THRESHOLD = 0.50
TOP_K = 3
KIND_PENALTY = 0.20    # фактически запрет
KIND_CONFLICT = {("корпус", "общежитие"), ("общежитие", "корпус")}


def precedent_kind(p: dict) -> str:
    loc = (p.get("location") or "").lower()
    text = f"{p.get('title', '')} {p.get('summary', '')}".lower()
    if loc.startswith("общежитие") or "общежити" in text:
        return "общежитие"
    if loc.startswith("корпус"):
        return "корпус"
    return ""


# Место в тексте прецедента. У обращений место вырезается перед эмбеддингом (location.strip_location), а у прецедента
# оно оставалось («Нет интернета на этажах общежития») — и сетевая жалоба из корпуса тянулась к прецеденту общежития
# не по сути, а из-за слова. Проверено 11.12 на dev — ХУЖЕ, по умолчанию выключено (флаг --strip для абляции):
# короткие тексты («Нет Wi-Fi. Нет интернета») становятся общими и притягивают всё подряд: без запрета по типу
# сеть в корпусе → PR-007 с 0.88 (с местом было 0.71), с запретом честных «не найдено» 14/18 вместо 16/18.
# Место прецедента — его отличительный признак внутри отдела, запрет «корпус ≠ общежитие» остаётся.
# «места в общежитии» (заселение) — суть, а не место: не трогаем. Колонку location не трогаем: она для запрета по типу.
_PLACE_RES = [   # только обстоятельства места; «между этажами», «одна аудитория», «в столовой» — суть, не трогаем
    r"(?i)(?<!места)\s+(?:в|во)\s+(?:вс[её]м\s+)?(?:общежитии|корпусе)\b",
    r"(?i)\s+на\s+(?:вс[её]х\s+|верхн\w+\s+)?этаж(?:е|ах)\b(?:\s+общежития)?",
    r"(?i)\s+в\s+(?:нескольких\s+|лекционной\s+)?аудитори(?:и|ях)\b(?:\s+(?:\d+\s+этажа|корпуса))?",
]


def strip_place(text: str) -> str:
    t = text
    for r in _PLACE_RES:
        t = re.sub(r, "", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def precedent_text(p: dict, strip: bool = False) -> str:
    t = f"{p['title']}. {p['summary']}"
    return strip_place(t) if strip else t


def group_kind(kinds) -> str:
    """Тип места группы: единственный известный тип у участников, иначе "" (не знаем — не запрещаем)."""
    ks = {k for k in kinds if k}
    return ks.pop() if len(ks) == 1 else ""


def _read(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


@dataclass
class PrecedentMatch:
    found: bool
    precedent: dict | None = None          # лучший выше порога
    score: float = 0.0
    alternatives: list = field(default_factory=list)   # [(precedent_id, score)] top-k отдела, для «почему»
    regulation: dict | None = None
    reason: str = ""

    def to_dict(self) -> dict:
        p = self.precedent
        return {
            "found": self.found,
            "precedent_id": p["precedent_id"] if p else None,
            "title": p["title"] if p else None,
            "summary": p["summary"] if p else None,
            "location": p["location"] if p else None,
            "resolution": p["resolution"] if p else None,
            "resolved_in_days": int(p["resolved_in_days"]) if p and p.get("resolved_in_days") else None,
            "closed_date": p["closed_date"] if p else None,
            "score": round(self.score, 3),
            "alternatives": [[i, round(s, 3)] for i, s in self.alternatives],
            "regulation_id": self.regulation["regulation_id"] if self.regulation else None,
            "regulation_title": self.regulation["title"] if self.regulation else None,
            "sla": self.regulation["sla"] if self.regulation else None,
            "reason": self.reason,
        }


class PrecedentIndex:
    def __init__(self, embedder, precedents: list[dict] | None = None, regulations: list[dict] | None = None,
                 threshold: float = THRESHOLD, reg_threshold: float = REG_THRESHOLD, strip: bool = False,
                 kind_penalty: float = KIND_PENALTY):
        self.embedder = embedder
        self.precedents = precedents if precedents is not None else _read(DATA / "precedents.csv")
        self.regulations = regulations if regulations is not None else _read(DATA / "regulations.csv")
        self.threshold = threshold
        self.reg_threshold = reg_threshold
        self.reg_by_id = {r["regulation_id"]: r for r in self.regulations}
        self.kinds = [precedent_kind(p) for p in self.precedents]
        self.kind_penalty = kind_penalty
        self.P = embedder.encode([precedent_text(p, strip) for p in self.precedents])
        self.R = embedder.encode([f"{r['title']}. {r['text']}" for r in self.regulations])

    @staticmethod
    def centroid(V: np.ndarray) -> np.ndarray:
        c = np.asarray(V, dtype=np.float32).reshape(-1, V.shape[-1]).mean(axis=0)
        return c / (np.linalg.norm(c) or 1.0)

    def search(self, V: np.ndarray, department_id: str, kinds=()) -> PrecedentMatch:
        """V — векторы обращений группы (или один вектор); department_id — отдел группы;
        kinds — типы мест участников (location.kind), для запрета «корпус ≠ общежитие»."""
        q = self.centroid(V)
        gk = group_kind(kinds)
        idx = [k for k, p in enumerate(self.precedents) if p["department_id"] == department_id]
        if not idx:
            return PrecedentMatch(False, regulation=self._regulation(q, department_id, None),
                                  reason=f"в архиве нет прецедентов отдела {department_id}")
        s = self.P[idx] @ q
        s = s - self.kind_penalty * np.array([(gk, self.kinds[k]) in KIND_CONFLICT for k in idx])
        order = np.argsort(-s)[:TOP_K]
        alts = [(self.precedents[idx[o]]["precedent_id"], float(s[o])) for o in order]
        best, score = self.precedents[idx[order[0]]], float(s[order[0]])
        if score < self.threshold:
            return PrecedentMatch(False, None, score, alts, self._regulation(q, department_id, None),
                                  f"прецедентов не найдено: ближайший {best['precedent_id']} «{best['title']}» — "
                                  f"похожесть {score:.2f} ниже порога {self.threshold:.2f}")
        return PrecedentMatch(True, best, score, alts, self._regulation(q, department_id, best),
                              f"похожий закрытый случай {best['precedent_id']} «{best['title']}» "
                              f"(похожесть {score:.2f})")

    def _regulation(self, q, department_id, precedent):
        if precedent and precedent.get("regulation_id") in self.reg_by_id:
            return self.reg_by_id[precedent["regulation_id"]]
        idx = [k for k, r in enumerate(self.regulations) if r["department_id"] == department_id]
        if not idx:
            return None
        s = self.R[idx] @ q
        k = int(np.argmax(s))
        return self.regulations[idx[k]] if s[k] >= self.reg_threshold else None


# ---------------------------------------------------------------- оценка


def _main():
    import argparse
    import sys
    from collections import defaultdict

    from unipulse.embed import Embedder, embed_text
    from unipulse.io import load_appeals
    from unipulse.location import extract
    from unipulse.pii import mask

    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--grid", action="store_true")
    ap.add_argument("--errors", action="store_true")
    ap.add_argument("--strip", action="store_true", help="вырезать место из текста прецедента (абляция, хуже)")
    ap.add_argument("--no-kind", action="store_true", help="без запрета «корпус ≠ общежитие»")
    a = ap.parse_args()

    df = load_appeals(DATA / f"appeals_{a.split}.csv")
    gold = {r["id"]: r for r in _read(DATA / f"appeals_{a.split}_gold.csv")}
    pg = {r["key"]: r for r in _read(DATA / "precedents_gold.csv") if r["split"] == a.split}
    masked = [mask(t)[0] for t in df.text]
    locs = [extract(m, b, r) for m, b, r in zip(masked, df.building, df.room)]
    texts = [embed_text(m, l) for m, l in zip(masked, locs)]
    emb = Embedder()
    V = emb.encode(texts)

    groups = defaultdict(list)   # эталонные группы жалоб: проблема или тема одиночных
    for k, i in enumerate(df.id):
        g = gold[i]
        if g["intent"] == "complaint":
            groups[(g["problem_id"] or g["topic_id"], g["department_id"])].append(k)

    def run(th, verbose=False):
        idx = PrecedentIndex(emb, threshold=th, strip=a.strip, kind_penalty=0.0 if a.no_kind else KIND_PENALTY)
        hit = miss_found = wrong = none_ok = none_bad = 0
        n_pos = n_neg = 0
        for (key, dep), ms in sorted(groups.items()):
            lab = pg.get(key)
            if lab is None:
                print(f"! нет разметки прецедента для {key}", file=sys.stderr)
                continue
            if lab["precedent_ids"] == "*":
                continue
            m = idx.search(V[ms], dep, [locs[k].kind for k in ms])
            want = set(filter(None, lab["precedent_ids"].split(";")))
            got = m.precedent["precedent_id"] if m.found else None
            if want:
                n_pos += 1
                if got in want:
                    hit += 1
                elif got is None:
                    miss_found += 1
                else:
                    wrong += 1
                ok = got in want
            else:
                n_neg += 1
                none_ok += got is None
                none_bad += got is not None
                ok = got is None
            if verbose and (not ok or a.errors is False):
                print(f"  {'✓' if ok else '✗'} {key:5s} {dep:5s} n={len(ms):2d} хотим {','.join(sorted(want)) or '—':22s} "
                      f"→ {got or '—'} ({m.score:.2f}; {', '.join(f'{i} {s:.2f}' for i, s in m.alternatives[:2])}) "
                      f"рег. {m.regulation['regulation_id'] if m.regulation else '—'}"
                      f" | {lab['note']}")
        return hit, n_pos, wrong, miss_found, none_ok, n_neg, none_bad

    if a.grid:
        print("порог  верный/есть  чужой  пропущен  «нет» верно/нет  ложный")
        for th in np.arange(0.50, 0.76, 0.02):
            h, np_, w, mf, no, nn, nb = run(th)
            print(f"{th:.2f}   {h:2d}/{np_:2d}        {w:2d}     {mf:2d}        {no:2d}/{nn:2d}          {nb:2d}")
        return
    h, np_, w, mf, no, nn, nb = run(THRESHOLD, verbose=True)
    print(f"\n{a.split}, порог {THRESHOLD}: прецедент найден верно {h}/{np_}, чужой {w}, пропущен {mf}; "
          f"«прецедентов не найдено» верно {no}/{nn}, ложный прецедент {nb}")


if __name__ == "__main__":
    _main()
