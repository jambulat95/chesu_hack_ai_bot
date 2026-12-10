#!/usr/bin/env python3
"""Наивный бейзлайн для таблицы абляции и проверки evaluate.py.

  маршрут:     совпадения ключевых слов из departments.csv (нет совпадений → UNKNOWN)
  группировка: одинаковый предсказанный отдел + один календарный день (группа от 2 обращений)

Запуск:
  python3 scripts/baseline.py --appeals data/appeals_dev.csv --out out/pred_baseline_dev.csv
  python3 scripts/baseline.py --gold data/appeals_dev_gold.csv --out out/pred_gold_dev.csv   # проверка: всё 100%
"""
import argparse
import csv
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def keyword_router(departments):
    rules = [(d["department_id"], [k.strip().lower() for k in d["keywords"].split(";") if k.strip()])
             for d in departments]

    def route(text):
        t = text.lower()
        scores = {dept: sum(k in t for k in kws) for dept, kws in rules}
        best = max(scores, key=scores.get)
        return best if scores[best] > 0 else "UNKNOWN"

    return route


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--appeals", default=str(ROOT / "data" / "appeals_dev.csv"))
    ap.add_argument("--gold", help="выдать разметку gold как предсказание (проверка оценщика)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    if args.gold:
        rows = list(csv.DictReader(open(args.gold, encoding="utf-8")))
        with open(args.out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "department_id", "problem_id", "incident_id", "intent", "kb_docs"])
            for r in rows:
                w.writerow([r["id"], r["department_id"], r["problem_id"], r["incident_id"],
                            r.get("intent", ""), r.get("kb_doc", "")])
        return

    route = keyword_router(list(csv.DictReader(open(ROOT / "data" / "departments.csv", encoding="utf-8"))))
    appeals = list(csv.DictReader(open(args.appeals, encoding="utf-8")))
    preds = {a["id"]: route(a["text"]) for a in appeals}
    buckets = defaultdict(list)
    for a in appeals:
        if preds[a["id"]] != "UNKNOWN":
            buckets[(preds[a["id"]], a["date"][:10])].append(a["id"])
    group = {}
    for k, (key, ids) in enumerate(sorted(buckets.items())):
        if len(ids) > 1:
            for i in ids:
                group[i] = f"G{k:03d}"
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "department_id", "problem_id", "incident_id", "intent"])
        for a in appeals:
            # наивное намерение: есть «?» или «как/где/можно ли/прошу/нужна» → вопрос/просьба, иначе жалоба
            t = a["text"].lower()
            if t.startswith(("прошу", "просим", "продлите")):
                intent = "request"
            elif "?" in t or any(w in t for w in ("как ", "где ", "можно ли", "нужна ", "какие документы")):
                intent = "question"
            else:
                intent = "complaint"
            w.writerow([a["id"], preds[a["id"]], group.get(a["id"], ""), "", intent])
    print(f"записано {len(appeals)} предсказаний → {args.out}")


if __name__ == "__main__":
    main()
