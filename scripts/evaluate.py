#!/usr/bin/env python3
"""Оценка предсказаний UniPulse по разметке gold. Только стандартная библиотека.

Формат предсказаний (CSV):
  id               обязателен
  department_id    отдел или UNKNOWN («Не определено»)
  problem_id       id группы-проблемы; пусто = одиночное обращение
  incident_id      (необязательно) id инцидента внутри проблемы
  intent           (необязательно) complaint | question | request | unknown
  kb_docs          (необязательно) найденные документы базы знаний по убыванию, через «;»;
                   пусто = система честно ответила «в базе ответа нет»

Запуск:
  python3 scripts/evaluate.py --pred out/pred_dev.csv
  python3 scripts/evaluate.py --pred out/pred_test.csv --gold data/appeals_test_gold.csv --errors --json out/metrics.json
"""
import argparse
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- загрузка


def load_gold(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    for r in rows:
        r["tags"] = set(t for t in r["tricky"].split(";") if t)
    return {r["id"]: r for r in rows}


def load_pred(path, gold):
    rows = {r["id"]: r for r in csv.DictReader(open(path, encoding="utf-8"))}
    missing = [i for i in gold if i not in rows]
    extra = [i for i in rows if i not in gold]
    if missing:
        print(f"! нет предсказаний для {len(missing)} обращений (считаю UNKNOWN + одиночное): {missing[:5]}…",
              file=sys.stderr)
    if extra:
        print(f"! {len(extra)} id нет в gold, игнорирую: {extra[:5]}…", file=sys.stderr)
    out = {}
    for i in gold:
        r = rows.get(i, {})
        out[i] = {
            "department_id": (r.get("department_id") or "UNKNOWN").strip() or "UNKNOWN",
            "problem_id": (r.get("problem_id") or "").strip(),
            "incident_id": (r.get("incident_id") or "").strip(),
            "intent": (r.get("intent") or "").strip(),
            "kb_docs": [d.strip() for d in (r.get("kb_docs") or "").split(";") if d.strip()],
            "has_intent": "intent" in r,
            "has_kb": "kb_docs" in r,
        }
    return out


def clusters_of(labels):
    """labels: id -> метка группы ('' = одиночное). Возвращает id -> ключ кластера (одиночные уникальны)."""
    return {i: (lab if lab else f"__single__{i}") for i, lab in labels.items()}


# ---------------------------------------------------------------- маршрутизация


def routing_metrics(gold, pred):
    ids = list(gold)
    y = [gold[i]["department_id"] for i in ids]
    p = [pred[i]["department_id"] for i in ids]
    labels = sorted(set(y) | set(p))
    per = {}
    for lab in labels:
        tp = sum(1 for a, b in zip(y, p) if a == lab and b == lab)
        fp = sum(1 for a, b in zip(y, p) if a != lab and b == lab)
        fn = sum(1 for a, b in zip(y, p) if a == lab and b != lab)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        per[lab] = {"precision": prec, "recall": rec, "f1": f1, "support": tp + fn}
    real = [lab for lab in labels if lab != "UNKNOWN" and per[lab]["support"] > 0]
    acc = sum(a == b for a, b in zip(y, p)) / len(ids)
    # Сколько система решилась распределить и насколько точно там, где решилась
    decided = [(a, b) for a, b in zip(y, p) if b != "UNKNOWN"]
    coverage = len(decided) / len(ids)
    acc_decided = sum(a == b for a, b in decided) / len(decided) if decided else 0.0
    confusion = Counter((a, b) for a, b in zip(y, p) if a != b)
    return {
        "accuracy": acc,
        "macro_f1": sum(per[lab]["f1"] for lab in real) / len(real) if real else 0.0,
        "coverage": coverage,
        "accuracy_when_decided": acc_decided,
        "per_department": per,
        "top_confusions": [{"gold": a, "pred": b, "count": c} for (a, b), c in confusion.most_common(8)],
    }


# ---------------------------------------------------------------- группировка


def pairwise(gold_lab, pred_lab, neutral_key=None):
    """Попарные P/R/F1. Пары, для которых neutral_key(a,b) истинно, не учитываются."""
    ids = list(gold_lab)
    tp = fp = fn = 0
    for a, b in combinations(ids, 2):
        g = bool(gold_lab[a]) and gold_lab[a] == gold_lab[b]
        p = bool(pred_lab[a]) and pred_lab[a] == pred_lab[b]
        if not g and neutral_key and neutral_key(a, b):
            continue
        if g and p:
            tp += 1
        elif p:
            fp += 1
        elif g:
            fn += 1
    prec = tp / (tp + fp) if tp + fp else (1.0 if not fn else 0.0)
    rec = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": prec, "recall": rec, "f1": f1, "tp": tp, "fp": fp, "fn": fn}


def bcubed(gold_lab, pred_lab, ids=None):
    gc, pc = clusters_of(gold_lab), clusters_of(pred_lab)
    gm, pm = defaultdict(set), defaultdict(set)
    for i in gold_lab:
        gm[gc[i]].add(i)
        pm[pc[i]].add(i)
    ids = ids if ids is not None else list(gold_lab)
    if not ids:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0, "n": 0}
    P = R = 0.0
    for i in ids:
        inter = len(gm[gc[i]] & pm[pc[i]])
        P += inter / len(pm[pc[i]])
        R += inter / len(gm[gc[i]])
    P, R = P / len(ids), R / len(ids)
    return {"precision": P, "recall": R, "f1": 2 * P * R / (P + R) if P + R else 0.0, "n": len(ids)}


def ari(gold_lab, pred_lab):
    gc, pc = clusters_of(gold_lab), clusters_of(pred_lab)
    n = len(gold_lab)
    cont = Counter((gc[i], pc[i]) for i in gold_lab)
    a = Counter(gc.values())
    b = Counter(pc.values())
    c2 = lambda x: x * (x - 1) / 2
    sum_ij = sum(c2(v) for v in cont.values())
    sum_a = sum(c2(v) for v in a.values())
    sum_b = sum(c2(v) for v in b.values())
    expected = sum_a * sum_b / c2(n)
    max_idx = (sum_a + sum_b) / 2
    return (sum_ij - expected) / (max_idx - expected) if max_idx != expected else 1.0


def problem_detection(gold, pred_lab, threshold=0.5):
    """Для каждой проблемы gold — лучший предсказанный кластер по Жаккару. Найдена, если J >= threshold."""
    gold_sets = defaultdict(set)
    for i, r in gold.items():
        if r["problem_id"]:
            gold_sets[r["problem_id"]].add(i)
    pred_sets = defaultdict(set)
    for i, lab in pred_lab.items():
        if lab:
            pred_sets[lab].add(i)
    report = []
    for pid, gs in sorted(gold_sets.items()):
        best, best_j, best_set = None, 0.0, set()
        for qid, ps in pred_sets.items():
            j = len(gs & ps) / len(gs | ps)
            if j > best_j:
                best, best_j, best_set = qid, j, ps
        report.append({
            "problem_id": pid,
            "title": next(gold[i]["problem_title"] for i in gs),
            "size": len(gs),
            "best_pred": best,
            "jaccard": best_j,
            "found": best_j >= threshold,
            "missed_ids": sorted(gs - best_set),
            "foreign_ids": sorted(best_set - gs),
        })
    return report


def impure_clusters(gold, pred_lab):
    """Предсказанные группы, смешавшие разные проблемы gold или проблему с одиночными: ложные объединения."""
    pred_sets = defaultdict(list)
    for i, lab in pred_lab.items():
        if lab:
            pred_sets[lab].append(i)
    bad = []
    for lab, members in pred_sets.items():
        probs = Counter(gold[i]["problem_id"] or "одиночное" for i in members)
        if len(probs) > 1:
            bad.append({"pred_group": lab, "size": len(members), "composition": dict(probs)})
    return sorted(bad, key=lambda x: -x["size"])


def tag_slices(gold, pred, pred_lab, gold_lab):
    """Качество на сложных случаях: маршрутизация и полнота группировки (B-cubed recall по таким обращениям)."""
    tags = sorted({t for r in gold.values() for t in r["tags"]})
    out = {}
    for t in tags:
        ids = [i for i, r in gold.items() if t in r["tags"]]
        grouped_ids = [i for i in ids if gold[i]["problem_id"]]
        entry = {
            "n": len(ids),
            "routing_accuracy": sum(pred[i]["department_id"] == gold[i]["department_id"] for i in ids) / len(ids),
        }
        if grouped_ids:
            entry["grouping_recall"] = bcubed(gold_lab, pred_lab, grouped_ids)["recall"]
            entry["grouping_precision"] = bcubed(gold_lab, pred_lab, grouped_ids)["precision"]
        out[t] = entry
    return out


# ---------------------------------------------------------------- намерение и база знаний


def intent_metrics(gold, pred):
    ids = [i for i in gold if gold[i].get("intent")]
    acc = sum(pred[i]["intent"] == gold[i]["intent"] for i in ids) / len(ids)
    conf = Counter((gold[i]["intent"], pred[i]["intent"] or "—") for i in ids if pred[i]["intent"] != gold[i]["intent"])
    return {"accuracy": acc, "n": len(ids),
            "top_confusions": [{"gold": a, "pred": b, "count": c} for (a, b), c in conf.most_common(6)]}


def kb_metrics(gold, pred):
    """Поиск по базе знаний — только на вопросах и просьбах (gold intent question/request)."""
    qs = [i for i, r in gold.items() if r.get("intent") in ("question", "request")]
    answerable = [i for i in qs if gold[i]["kb_doc"]]
    unanswerable = [i for i in qs if not gold[i]["kb_doc"]]
    hit1 = sum(pred[i]["kb_docs"][:1] == [gold[i]["kb_doc"]] for i in answerable)
    hit3 = sum(gold[i]["kb_doc"] in pred[i]["kb_docs"][:3] for i in answerable)
    false_abstain = sum(not pred[i]["kb_docs"] for i in answerable)
    correct_abstain = sum(not pred[i]["kb_docs"] for i in unanswerable)
    personal = [i for i in answerable if "personal" in gold[i]["tags"]]
    misses = [f"{i}:{gold[i]['kb_doc']}→{','.join(pred[i]['kb_docs'][:3]) or 'пусто'}"
              for i in answerable if gold[i]["kb_doc"] not in pred[i]["kb_docs"][:3]]
    return {
        "n_questions": len(qs), "n_answerable": len(answerable), "n_unanswerable": len(unanswerable),
        "hit_at_1": hit1 / len(answerable) if answerable else 0.0,
        "hit_at_3": hit3 / len(answerable) if answerable else 0.0,
        "false_abstain": false_abstain / len(answerable) if answerable else 0.0,
        "correct_abstain": correct_abstain / len(unanswerable) if unanswerable else 0.0,
        "personal_hit_at_3": (sum(gold[i]["kb_doc"] in pred[i]["kb_docs"][:3] for i in personal) / len(personal))
        if personal else None,
        "misses": misses,
    }


# ---------------------------------------------------------------- отчёт


def pct(x):
    return f"{100 * x:5.1f}%"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pred", required=True)
    ap.add_argument("--gold", default=str(ROOT / "data" / "appeals_dev_gold.csv"))
    ap.add_argument("--json", help="сохранить все метрики в JSON")
    ap.add_argument("--errors", action="store_true", help="показать ошибки по id")
    args = ap.parse_args()

    gold = load_gold(args.gold)
    pred = load_pred(args.pred, gold)

    gold_prob = {i: r["problem_id"] for i, r in gold.items()}
    pred_prob = {i: p["problem_id"] for i, p in pred.items()}
    topic = {i: r.get("topic_id", "") for i, r in gold.items()}

    def neutral(a, b):
        return bool(topic[a]) and topic[a] == topic[b]

    routing = routing_metrics(gold, pred)
    pw = pairwise(gold_prob, pred_prob, neutral)
    b3 = bcubed(gold_prob, pred_prob)
    detection = problem_detection(gold, pred_prob)
    impure = impure_clusters(gold, pred_prob)
    slices = tag_slices(gold, pred, pred_prob, gold_prob)

    has_inc = any(p["incident_id"] for p in pred.values())
    inc = None
    if has_inc:
        gold_inc = {i: r["incident_id"] for i, r in gold.items()}
        pred_inc = {i: (p["problem_id"] + "/" + p["incident_id"]) if p["incident_id"] else "" for i, p in pred.items()}
        inc = pairwise(gold_inc, pred_inc, neutral)

    n_pred_groups = len({v for v in pred_prob.values() if v})
    n_gold_groups = len({v for v in gold_prob.values() if v})
    found = sum(d["found"] for d in detection)

    print(f"\n=== UniPulse eval: {Path(args.pred).name} vs {Path(args.gold).name} ({len(gold)} обращений) ===\n")
    print("МАРШРУТИЗАЦИЯ")
    print(f"  accuracy {pct(routing['accuracy'])}   macro-F1 {pct(routing['macro_f1'])}   "
          f"coverage {pct(routing['coverage'])}   accuracy когда решилась {pct(routing['accuracy_when_decided'])}")
    for lab, m in sorted(routing["per_department"].items()):
        print(f"    {lab:8s} P {pct(m['precision'])}  R {pct(m['recall'])}  F1 {pct(m['f1'])}  n={m['support']}")
    if routing["top_confusions"]:
        print("  частые ошибки: " + ", ".join(f"{c['gold']}→{c['pred']}×{c['count']}" for c in routing["top_confusions"]))

    print("\nГРУППИРОВКА (уровень проблем)")
    print(f"  pairwise   P {pct(pw['precision'])}  R {pct(pw['recall'])}  F1 {pct(pw['f1'])}   "
          f"(TP {pw['tp']}, FP {pw['fp']}, FN {pw['fn']})")
    print(f"  B-cubed    P {pct(b3['precision'])}  R {pct(b3['recall'])}  F1 {pct(b3['f1'])}")
    print(f"  ARI        {ari(gold_prob, pred_prob):.3f}")
    print(f"  групп: предсказано {n_pred_groups}, в gold {n_gold_groups};  найдено проблем {found}/{n_gold_groups} (Жаккар ≥ 0.5)")
    if inc:
        print(f"  инциденты  P {pct(inc['precision'])}  R {pct(inc['recall'])}  F1 {pct(inc['f1'])}")
    print(f"  ложных объединений (смешанных групп): {len(impure)}")

    print("\nПРОБЛЕМЫ")
    for d in detection:
        mark = "✓" if d["found"] else "✗"
        print(f"  {mark} {d['problem_id']:5s} J={d['jaccard']:.2f}  n={d['size']:2d}  "
              f"пропущено {len(d['missed_ids']):2d}  чужих {len(d['foreign_ids']):2d}  {d['title']}")

    print("\nСЛОЖНЫЕ СЛУЧАИ")
    for t, m in slices.items():
        line = f"  {t:20s} n={m['n']:3d}  маршрут {pct(m['routing_accuracy'])}"
        if "grouping_recall" in m:
            line += f"  группировка P {pct(m['grouping_precision'])} R {pct(m['grouping_recall'])}"
        print(line)

    has_intent_gold = any(r.get("intent") for r in gold.values())
    intents = kbm = None
    if has_intent_gold and any(p["has_intent"] for p in pred.values()):
        intents = intent_metrics(gold, pred)
        print(f"\nНАМЕРЕНИЕ (жалоба / вопрос / просьба)\n  accuracy {pct(intents['accuracy'])}  n={intents['n']}")
        if intents["top_confusions"]:
            print("  частые ошибки: " + ", ".join(f"{c['gold']}→{c['pred']}×{c['count']}" for c in intents["top_confusions"]))
    if has_intent_gold and any(p["has_kb"] for p in pred.values()):
        kbm = kb_metrics(gold, pred)
        print(f"\nБАЗА ЗНАНИЙ (вопросы и просьбы: {kbm['n_questions']}, с ответом в базе {kbm['n_answerable']}, без {kbm['n_unanswerable']})")
        print(f"  нужный документ: hit@1 {pct(kbm['hit_at_1'])}  hit@3 {pct(kbm['hit_at_3'])}")
        print(f"  честное «не знаю» там, где ответа нет: {pct(kbm['correct_abstain'])}   "
              f"ложное «не знаю»: {pct(kbm['false_abstain'])}")
        if kbm["personal_hit_at_3"] is not None:
            print(f"  личные вопросы (нужен чек-лист оператору): hit@3 {pct(kbm['personal_hit_at_3'])}")

    if args.errors:
        print("\nОШИБКИ")
        if kbm and kbm["misses"]:
            print("  база знаний, нужный документ не в топ-3: " + ", ".join(kbm["misses"][:30]))
        for d in detection:
            if d["missed_ids"] or d["foreign_ids"]:
                print(f"  {d['problem_id']}: пропущены {d['missed_ids']}  чужие {d['foreign_ids']}")
        for c in impure[:15]:
            print(f"  смешанная группа {c['pred_group']} ({c['size']}): {c['composition']}")
        wrong = [i for i in gold if pred[i]["department_id"] != gold[i]["department_id"]]
        print(f"  маршрут неверен ({len(wrong)}): " + ", ".join(
            f"{i}:{gold[i]['department_id']}→{pred[i]['department_id']}" for i in wrong[:40]))

    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        json.dump({
            "routing": routing, "grouping_pairwise": pw, "grouping_bcubed": b3,
            "ari": ari(gold_prob, pred_prob), "incident_pairwise": inc,
            "problems_found": found, "problems_total": n_gold_groups, "pred_groups": n_pred_groups,
            "problem_detection": detection, "impure_clusters": impure, "slices": slices,
            "intent": intents, "knowledge_base": kbm,
        }, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"\nJSON: {args.json}")


if __name__ == "__main__":
    main()
