"""Сквозной пайплайн: DataFrame обращений → маршрут, намерение, место, группы, полный результат для UI.

Стадии накопительные (для абляции):
  baseline  — ключевые слова + «отдел + день» (как scripts/baseline.py)
  embed     — + bge-m3: маршрут по прототипам, группировка по смыслу БЕЗ места
  location  — + место: запрет по зданию, 2-й проход, правило места в маршруте (полный режим без LLM)
  llm       — + LLM-извлечение (T10–T11; пока недоступно → как location)
  verify    — + LLM-проверка групп (T18; пока недоступно → как llm)

Всё, что попадает в результат, — только маскированный текст.
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from dataclasses import asdict

import numpy as np
import pandas as pd

STAGES = ["baseline", "embed", "location", "llm", "verify"]
IMPLEMENTED = {"baseline", "embed", "location", "llm"}
LLM_ROUTE_CONF = 0.6   # маршрутизатор не уверен (или UNKNOWN) → отдел от LLM, если он есть


def _baseline_groups(depts, ts):
    buckets = defaultdict(list)
    for i, (d, t) in enumerate(zip(depts, ts)):
        if d != "UNKNOWN":
            buckets[(d, t.strftime("%Y-%m-%d") if pd.notna(t) else "")].append(i)
    problem = [""] * len(depts)
    k = 0
    for key in sorted(buckets):
        if len(buckets[key]) > 1:
            k += 1
            for i in buckets[key]:
                problem[i] = f"G{k:03d}"
    return problem


def run(df: pd.DataFrame, stage: str = "location", no_llm: bool = False, embedder=None, router=None,
        params=None, llm=None, log=print) -> dict:
    """df — из unipulse.io.load_appeals. Возвращает dict: meta, appeals, problems, blocked."""
    from unipulse.intent import rule_intent
    from unipulse.location import extract
    from unipulse.pii import mask

    if stage not in STAGES:
        raise ValueError(f"stage ∈ {STAGES}")
    requested = stage
    if no_llm and STAGES.index(stage) > STAGES.index("location"):
        stage = "location"
    effective = stage
    while effective not in IMPLEMENTED:
        effective = STAGES[STAGES.index(effective) - 1]
    if effective != stage:
        log(f"! стадия {stage} ещё не реализована (LLM-проверка групп: T18) → работаю как {effective}")
    lvl = STAGES.index(effective)
    timings = {}

    t0 = time.time()
    masked, pii_counts = [], Counter()
    for x in df.text:
        m, found = mask(x)
        masked.append(m)
        pii_counts.update(found)
    timings["pii"] = time.time() - t0

    t0 = time.time()
    locs = [extract(m, b, r) for m, b, r in zip(masked, df.building, df.room)]
    timings["location"] = time.time() - t0
    ts = list(df.ts)
    n = len(df)
    extractions = None
    if lvl >= STAGES.index("llm"):
        from unipulse.extract import Extractor
        from unipulse.llm import LLM
        t0 = time.time()
        llm = llm or LLM()
        extractions = Extractor(llm).extract_many(masked)
        timings["llm_extract"] = time.time() - t0
        intents = [e.intent for e in extractions]
        n_llm = sum(e.source != "rules" for e in extractions)
        if n_llm == 0:
            log("! LLM недоступен и кэша нет → намерение и суть по правилам (результат = стадия location)")
        elif n_llm < n:
            log(f"! LLM ответил на {n_llm}/{n}; остальные — по правилам")
    else:
        intents = [rule_intent(m) for m in masked]

    groups = None
    embed_texts = list(masked)
    if lvl == 0:
        from unipulse.router import Router
        router0 = Router(None, use_embed=False)
        routes = router0.route_batch(masked)
        problem = _baseline_groups([r.department_id for r in routes], ts)
        incident = [""] * n
    else:
        from unipulse.embed import Embedder, embed_text
        from unipulse.group import Params, group
        from unipulse.router import Router

        use_loc = lvl >= STAGES.index("location")
        t0 = time.time()
        embedder = embedder or Embedder()
        embed_texts = [embed_text(m, l) for m, l in zip(masked, locs)]
        if extractions:
            from unipulse.extract import essence_text
            embed_texts = [essence_text(e, t) for e, t in zip(extractions, embed_texts)]
        V = embedder.encode(embed_texts)
        timings["embed"] = time.time() - t0

        t0 = time.time()
        router = router or Router(embedder)
        kinds = [l.kind for l in locs] if use_loc else None
        routes = router.route_batch(masked, embed_texts, kinds, **({} if use_loc else {"loc_rules": {}}))
        if extractions:
            from unipulse.router import Route
            for i, e in enumerate(extractions):
                r = routes[i]
                if e.department_id and e.department_id != r.department_id and (
                        r.department_id == "UNKNOWN" or r.confidence < LLM_ROUTE_CONF):
                    routes[i] = Route(e.department_id, r.confidence, "llm", r.alternatives, r.keywords,
                                      f"LLM: {e.essence or ''}")
        timings["route"] = time.time() - t0

        t0 = time.time()
        buildings = [l.building for l in locs] if use_loc else [""] * n
        rooms = [l.room for l in locs] if use_loc else [""] * n
        eligible = [x == "complaint" for x in intents]
        params = params or Params()
        groups = group(V, buildings, rooms, ts, [r.department_id for r in routes], eligible, params)
        problem, incident = groups.problem, groups.incident
        timings["group"] = time.time() - t0

    ids = list(df.id)

    def ref(x: str) -> str:
        """single:<индекс> → single:<id обращения>."""
        return f"single:{ids[int(x.split(':')[1])]}" if x.startswith("single:") else x

    appeals = []
    for i in range(n):
        r, l = routes[i], locs[i]
        appeals.append({
            "id": ids[i],
            "date": df.date.iloc[i],
            "text": masked[i],
            "text_for_embedding": embed_texts[i],
            "intent": intents[i],
            "location": {"building": l.building, "room": l.room, "building_src": l.building_src,
                         "room_src": l.room_src, "kind": l.kind, "label": l.label()},
            "route": {"department_id": r.department_id, "confidence": round(r.confidence, 3),
                      "method": r.method, "alternatives": [[d, round(p, 3)] for d, p in r.alternatives],
                      "keywords": r.keywords, "evidence": r.evidence},
            "problem_id": problem[i],
            "incident_id": incident[i],
            "place_not_specified": bool(groups and i in groups.no_place),
            "possibly_related": [ref(c) for c in groups.candidates.get(i, [])] if groups else [],
            "extraction": extractions[i].to_dict() if extractions else None,
        })

    # Проблемы: состав, масштаб, отдел (большинство), представитель (медоид), инциденты
    members = defaultdict(list)
    for i, p in enumerate(problem):
        if p:
            members[p].append(i)
    problems = []
    for lab, ms in members.items():
        dep = Counter(routes[i].department_id for i in ms).most_common(1)[0][0]
        times = [ts[i] for i in ms if pd.notna(ts[i])]
        if lvl >= 1:
            sub = V[ms] @ V[ms].T
            rep = ms[int(np.argmax(sub.mean(axis=1)))]
        else:
            rep = ms[0]
        incs = defaultdict(list)
        for i in ms:
            if incident[i]:
                incs[incident[i]].append(ids[i])
        places = sorted({locs[i].label() for i in ms if locs[i].known and i not in (groups.no_place if groups else ())})
        problems.append({
            "problem_id": lab,
            "department_id": dep,
            "building": groups.building_of.get(lab, "") if groups else "",
            "size": len(ms),
            "appeal_ids": [ids[i] for i in ms],
            "place_not_specified_ids": [ids[i] for i in ms if groups and i in groups.no_place],
            "incidents": [{"incident_id": k, "appeal_ids": v} for k, v in sorted(incs.items())],
            "places": places,
            "period": [min(times).strftime("%Y-%m-%d %H:%M"), max(times).strftime("%Y-%m-%d %H:%M")] if times else None,
            "representative_id": ids[rep],
            "representative_text": masked[rep],
        })
    problems.sort(key=lambda p: (-p["size"], p["problem_id"]))

    blocked = []
    if groups:
        for la, lb, s, why in groups.blocked:
            blocked.append({"a": ref(la), "b": ref(lb), "similarity": round(s, 3), "reason": why})

    meta = {
        "stage_requested": requested, "stage": effective, "no_llm": no_llm or lvl < STAGES.index("llm"),
        "n_appeals": n, "n_problems": len(problems),
        "n_in_problems": sum(p["size"] for p in problems),
        "n_possibly_related": sum(1 for a in appeals if a["possibly_related"]),
        "pii_masked": dict(pii_counts),
        "intents": dict(Counter(intents)),
        "llm_sources": dict(Counter(e.source for e in extractions)) if extractions else {},
        "departments": dict(Counter(r.department_id for r in routes)),
        "params": asdict(params) if params else {},
        "timings_sec": {k: round(v, 2) for k, v in timings.items()},
    }
    return {"meta": meta, "appeals": appeals, "problems": problems, "blocked": blocked}


def predictions(result: dict) -> list[dict]:
    """Строки для scripts/evaluate.py: id, department_id, problem_id, incident_id, intent."""
    return [{"id": a["id"], "department_id": a["route"]["department_id"], "problem_id": a["problem_id"],
             "incident_id": a["incident_id"], "intent": a["intent"]} for a in result["appeals"]]
