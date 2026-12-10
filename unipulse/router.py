"""Маршрутизация обращения в ОДИН отдел + уверенность.

Слои:
  1. Ключевые слова departments.csv (по началу слова) → бонус к счёту отдела.
  2. Эмбеддинг-классификатор: близость к «прототипам» отдела — зоны ответственности, прецеденты, регламенты,
     заголовки и пункты базы знаний, короткие примеры data/route_examples.csv (включая класс UNKNOWN для
     расплывчатых «помогите, всё плохо»). Счёт отдела = среднее top-k похожестей.
  3. (позже, T11) LLM при низкой уверенности.
  4. UNKNOWN («Не определено»), если лучший — класс UNKNOWN или уверенность ниже порога.

Примеры dev в прототипы не попадают: метрика на dev честная (кроме подбора порогов).

Оценка: .venv/bin/python -m unipulse.router [--errors] [--grid]
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# Пороги и веса подобраны на dev (см. --grid); на test не подбираем.
TOP_K = 3
KW_BONUS = 0.02         # за каждое совпадение ключевого слова
KW_BONUS_CAP = 0.06
TEMPERATURE = 0.02      # softmax по счетам отделов → уверенность
MIN_SCORE = 0.45        # лучший счёт ниже → UNKNOWN
MIN_CONF = 0.0          # уверенность ниже → UNKNOWN (0 = не используется, см. --grid)
# Правило места: бытовые условия в учебном корпусе — АХЧ, в общежитии — студгородок.
# После вырезания места из текста эмбеддинг этого не видит, поэтому решает код.
LOC_PENALTY = 0.20  # фактически запрет: по departments.csv зоны не пересекаются
LOC_RULES = {"корпус": {"DORM": -LOC_PENALTY}, "общежитие": {"AHCH": -LOC_PENALTY}}


@dataclass
class Route:
    department_id: str
    confidence: float
    method: str                           # keywords | embed | hybrid | unknown
    alternatives: list = field(default_factory=list)  # [(отдел, вероятность)] топ-3
    keywords: list = field(default_factory=list)      # сработавшие ключевые слова
    evidence: str = ""                                 # ближайший прототип лучшего отдела


def load_departments():
    return list(csv.DictReader(open(DATA / "departments.csv", encoding="utf-8")))


def _kb_prototypes():
    out = []
    kb = DATA / "kb"
    if not (kb / "index.csv").exists():
        return out
    for r in csv.DictReader(open(kb / "index.csv", encoding="utf-8")):
        dep = r["department_id"]
        title = re.sub(r"\s*\(демо\)", "", r["title"])
        out.append((dep, title, f"kb:{r['doc_id']}"))
        text = (kb / r["file"]).read_text(encoding="utf-8")
        for line in text.splitlines():
            m = re.match(r"^##\s+\d+\.\s+(.+)", line)
            if m:
                out.append((dep, f"{title}: {m.group(1)}", f"kb:{r['doc_id']}"))
            m = re.match(r"^(\d+\.\d+)\.\s+(.+)", line)
            if m:
                out.append((dep, m.group(2)[:300], f"kb:{r['doc_id']} п.{m.group(1)}"))
    return out


def build_prototypes(departments):
    protos = []  # (отдел, текст, источник)
    for d in departments:
        protos.append((d["department_id"], f"{d['name']}: {d['responsibility']}", "departments"))
        for item in d["responsibility"].split(","):
            if item.strip():
                protos.append((d["department_id"], item.strip(), "departments"))
    for r in csv.DictReader(open(DATA / "precedents.csv", encoding="utf-8")):
        protos.append((r["department_id"], f"{r['title']}. {r['summary']}", f"precedent:{r['precedent_id']}"))
    for r in csv.DictReader(open(DATA / "regulations.csv", encoding="utf-8")):
        protos.append((r["department_id"], r["title"], f"regulation:{r['regulation_id']}"))
    protos += _kb_prototypes()
    ex = DATA / "route_examples.csv"
    if ex.exists():
        for r in csv.DictReader(open(ex, encoding="utf-8")):
            protos.append((r["department_id"], r["text"], "example"))
    return protos


class Router:
    def __init__(self, embedder, departments=None, use_embed=True, use_keywords=True):
        self.departments = departments or load_departments()
        self.dept_ids = [d["department_id"] for d in self.departments]
        self.classes = self.dept_ids + ["UNKNOWN"]
        self.use_embed, self.use_keywords = use_embed, use_keywords
        self.kw = {d["department_id"]: [k.strip().lower() for k in d["keywords"].split(";") if k.strip()]
                   for d in self.departments}
        self.kw_re = {dep: [(k, re.compile(r"(?<![а-яёa-z])" + re.escape(k))) for k in kws]
                      for dep, kws in self.kw.items()}
        self.embedder = embedder
        if use_embed:
            self.protos = build_prototypes(self.departments)
            self.P = embedder.encode([p[1] for p in self.protos])
            self.proto_dept = np.array([p[0] for p in self.protos])

    # ---------------------------------------------------------------- слои

    def keyword_hits(self, text: str) -> dict:
        t = text.lower().replace("ё", "е")
        hits = {}
        for dep, pats in self.kw_re.items():
            found = [k for k, rx in pats if rx.search(t) or rx.search(text.lower())]
            if found:
                hits[dep] = found
        return hits

    def class_scores(self, V: np.ndarray) -> np.ndarray:
        """(n, len(classes)): среднее top-k похожестей к прототипам класса."""
        S = V @ self.P.T
        out = np.full((len(V), len(self.classes)), -1.0, dtype=np.float32)
        for j, c in enumerate(self.classes):
            cols = np.where(self.proto_dept == c)[0]
            if len(cols) == 0:
                continue
            k = min(TOP_K, len(cols))
            part = np.sort(S[:, cols], axis=1)[:, -k:]
            out[:, j] = part.mean(axis=1)
        return out

    # ---------------------------------------------------------------- маршрут

    def route_batch(self, texts: list[str], embed_texts: list[str] | None = None, kinds: list[str] | None = None,
                    kw_bonus=KW_BONUS, min_score=MIN_SCORE, min_conf=MIN_CONF,
                    loc_rules=LOC_RULES) -> list[Route]:
        """texts — маскированные тексты (для ключевых слов), embed_texts — подготовленные (embed.embed_text),
        kinds — тип места из location.extract (корпус / общежитие / …) для правила места."""
        kinds = kinds or [""] * len(texts)
        embed_texts = embed_texts or texts
        hits = [self.keyword_hits(t) if self.use_keywords else {} for t in texts]
        if not self.use_embed:
            return [self._keywords_only(h) for h in hits]
        V = self.embedder.encode(embed_texts)
        base = self.class_scores(V)
        S = V @ self.P.T
        routes = []
        for i in range(len(texts)):
            sc = base[i].copy()
            for dep, ks in hits[i].items():
                sc[self.classes.index(dep)] += min(kw_bonus * len(ks), KW_BONUS_CAP)
            for dep, delta in (loc_rules or {}).get(kinds[i], {}).items():
                sc[self.classes.index(dep)] += delta
            z = (sc - sc.max()) / TEMPERATURE
            p = np.exp(z) / np.exp(z).sum()
            order = np.argsort(-p)
            best = self.classes[order[0]]
            alts = [(self.classes[j], float(p[j])) for j in order[:3]]
            cols = np.where(self.proto_dept == best)[0]
            evidence = self.protos[cols[np.argmax(S[i, cols])]][1] if len(cols) else ""
            method = "hybrid" if hits[i] else "embed"
            if best == "UNKNOWN" or sc[order[0]] < min_score or p[order[0]] < min_conf:
                routes.append(Route("UNKNOWN", float(p[order[0]]), "unknown", alts,
                                    sorted({k for ks in hits[i].values() for k in ks}), evidence))
            else:
                routes.append(Route(best, float(p[order[0]]), method, alts, hits[i].get(best, []), evidence))
        return routes

    def _keywords_only(self, h: dict) -> Route:
        if not h:
            return Route("UNKNOWN", 0.0, "unknown")
        ranked = sorted(h.items(), key=lambda x: -len(x[1]))
        total = sum(len(v) for v in h.values())
        dep, ks = ranked[0]
        return Route(dep, len(ks) / total, "keywords", [(d, len(k) / total) for d, k in ranked[:3]], ks)


# ---------------------------------------------------------------- оценка на dev


def _prepare(split="dev"):
    from unipulse.embed import embed_text
    from unipulse.io import load_appeals
    from unipulse.location import extract
    from unipulse.pii import mask

    df = load_appeals(DATA / f"appeals_{split}.csv")
    masked = [mask(t)[0] for t in df.text]
    locs = [extract(m, b, r) for m, b, r in zip(masked, df.building, df.room)]
    prepared = [embed_text(m, loc) for m, loc in zip(masked, locs)]
    kinds = [loc.kind for loc in locs]
    gold = {r["id"]: r for r in csv.DictReader(open(DATA / f"appeals_{split}_gold.csv", encoding="utf-8"))}
    return df, masked, prepared, kinds, [gold[i]["department_id"] for i in df.id], gold


def _acc(routes, y):
    pred = [r.department_id for r in routes]
    acc = np.mean([a == b for a, b in zip(pred, y)])
    dec = [(a, b) for a, b in zip(pred, y) if a != "UNKNOWN"]
    return acc, len(dec) / len(y), np.mean([a == b for a, b in dec]) if dec else 0.0


def _main():
    import argparse
    from collections import Counter

    from unipulse.embed import Embedder

    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--errors", action="store_true")
    ap.add_argument("--grid", action="store_true")
    a = ap.parse_args()

    df, masked, prepared, kinds, y, gold = _prepare(a.split)
    emb = Embedder()
    variants = {
        "ключевые слова": Router(emb, use_embed=False),
        "эмбеддинги": Router(emb, use_keywords=False),
        "эмбеддинги + ключевые слова": Router(emb),
    }
    print(f"{a.split}: {len(y)} обращений, прототипов {len(variants['эмбеддинги'].protos)}")
    for name, r in variants.items():
        acc, cov, accd = _acc(r.route_batch(masked, prepared, loc_rules={}), y)
        print(f"  {name:30s} accuracy {acc:6.1%}   coverage {cov:6.1%}   точность когда решил {accd:6.1%}")
    router = variants["эмбеддинги + ключевые слова"]
    acc, cov, accd = _acc(router.route_batch(masked, prepared, kinds), y)
    print(f"  {'+ правило места':30s} accuracy {acc:6.1%}   coverage {cov:6.1%}   точность когда решил {accd:6.1%}")
    if a.grid:
        print("\nсетка (kw_bonus, min_score, min_conf) → accuracy / UNKNOWN recall:")
        unk = [i for i, t in enumerate(y) if t == "UNKNOWN"]
        res = []
        for kb in (0.0, 0.02, 0.03, 0.05):
            for ms in (0.0, 0.40, 0.45, 0.50, 0.55):
                for mc in (0.0, 0.4, 0.5, 0.6):
                    rs = router.route_batch(masked, prepared, kinds, kw_bonus=kb, min_score=ms, min_conf=mc)
                    acc, cov, accd = _acc(rs, y)
                    ur = np.mean([rs[i].department_id == "UNKNOWN" for i in unk]) if unk else 0
                    res.append((acc, kb, ms, mc, cov, accd, ur))
        for acc, kb, ms, mc, cov, accd, ur in sorted(res, reverse=True)[:12]:
            print(f"  kw={kb:.2f} score≥{ms:.2f} conf≥{mc:.1f}: acc {acc:.1%} coverage {cov:.1%} "
                  f"точн. решённых {accd:.1%} UNKNOWN найдено {ur:.0%}")
    routes = router.route_batch(masked, prepared, kinds)
    if a.errors:
        conf = Counter((t, r.department_id) for r, t in zip(routes, y) if r.department_id != t)
        print("\nчастые ошибки:", ", ".join(f"{g}→{p}×{c}" for (g, p), c in conf.most_common(12)))
        for i, (r, t) in enumerate(zip(routes, y)):
            if r.department_id != t:
                print(f"  {df.id[i]} {t}→{r.department_id} ({r.confidence:.2f}) {prepared[i][:70]!r}  ~ {r.evidence[:50]!r}")


if __name__ == "__main__":
    _main()
