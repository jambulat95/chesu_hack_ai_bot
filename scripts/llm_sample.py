"""T12: прогон N обращений через Extractor на живой модели — валидность, задержка, точность намерения и отдела.

    .venv/bin/python scripts/llm_sample.py --input data/appeals_dev.csv --n 30

Выборка детерминированная: каждое k-е обращение (равномерно по файлу). Gold читается ТОЛЬКО здесь, для оценки,
в пайплайн не подаётся. Результат: таблица в консоль + out/llm_sample_<файл>.csv.
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from unipulse.extract import PLACE_IN_ESSENCE, Extractor  # noqa: E402
from unipulse.io import load_appeals  # noqa: E402
from unipulse.llm import LLM  # noqa: E402
from unipulse.pii import mask  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/appeals_dev.csv")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()

    inp = Path(a.input)
    df = load_appeals(inp)
    step = max(1, len(df) // a.n)
    df = df.iloc[::step].head(a.n)
    gold = {r["id"]: r for r in csv.DictReader(open(inp.with_name(inp.stem + "_gold.csv"), encoding="utf-8"))}

    texts = [mask(t)[0] for t in df["text"]]
    llm = LLM()
    t0 = time.time()
    exs = Extractor(llm).extract_many(texts, workers=a.workers)
    wall = time.time() - t0

    rows, src = [], Counter()
    for (_, r), text, ex in zip(df.iterrows(), texts, exs):
        g = gold[r["id"]]
        src[ex.source] += 1
        rows.append({
            "id": r["id"], "text": text, "source": ex.source, "error": ex.error,
            "intent": ex.intent, "gold_intent": g["intent"],
            "department_id": ex.department_id or "", "gold_dept": g["department_id"],
            "essence": ex.essence or "", "object": ex.object or "", "symptom": ex.symptom or "",
            "urgency": ex.urgency or "", "repeat": ex.repeat, "tricky": g.get("tricky", ""),
        })

    llm_rows = [x for x in rows if x["source"] != "rules"]
    n = len(llm_rows) or 1
    intent_ok = sum(x["intent"] == x["gold_intent"] for x in llm_rows)
    dept_ok = sum(x["department_id"] == x["gold_dept"] for x in llm_rows)
    place = sum(bool(PLACE_IN_ESSENCE.search(x["essence"])) for x in llm_rows)
    latin = sum(any("a" <= ch.lower() <= "z" for ch in x["symptom"]) and not any("а" <= ch.lower() <= "я" for ch in x["symptom"])
                for x in llm_rows)

    print(f"{len(rows)} обращений за {wall:.1f} с ({wall / len(rows):.2f} с/обр. при {a.workers} потоках); источники: {dict(src)}")
    print(f"LLM-ответов {len(llm_rows)}: намерение {intent_ok}/{n}, отдел {dept_ok}/{n}, "
          f"место в сути {place}, симптом не по-русски {latin}")
    for x in rows:
        mark = ("" if x["intent"] == x["gold_intent"] else " INTENT") + ("" if x["department_id"] == x["gold_dept"] else " DEPT")
        print(f"{x['id']} [{x['source']}]{mark}\n   {x['text'][:110]}\n   → {x['intent']}/{x['gold_intent']} "
              f"{x['department_id'] or '-'}/{x['gold_dept']} | суть: {x['essence']} | {x['urgency']} rep={x['repeat']}"
              + (f" | ошибка: {x['error']}" if x["error"] else ""))

    out = ROOT / "out" / f"llm_sample_{inp.stem}.csv"
    out.parent.mkdir(exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"→ {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
