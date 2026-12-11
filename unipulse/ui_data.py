"""Результат пайплайна → JSON для веб-интерфейса (очередь оператора + дашборд руководства).

Один формат и для файла `web/data/demo.js` (работает с file://), и для `GET /api/data` локального сервера.
Всё берётся из настоящих модулей: карточки — cards.py, черновики — drafts.py, прецеденты — precedents.py,
пункты базы знаний — answer.py. Здесь только раскладка по экранам, никаких своих эвристик. Только маскированный текст.

Формат (верхний уровень):
  meta         — счётчики, стадия, источник, время сборки
  departments  — [{id, name, responsibility}] (+ UNKNOWN «Не определено»)
  groups       — единицы очереди оператора: инцидент → остаток проблемы → одиночное обращение
                 {gid, kind (incident | repeat_single | problem_rest | single), problem_id, department_id, intent, title, appeal_ids, places, start, end,
                  route_confidence, route_alternatives, regulation, precedent, kb[], draft, draft_mode,
                  operator_note, checklist, repeat_of, why_merged[], why_not[], possibly_related[], needs_review}
  problems     — карточки руководства по приоритету {problem_id, title, label, department_id, size, places, period,
                  quotes, regulation, precedent, repeat, repeat_after_fix, history_here, priority (число),
                  priority_detail, why_merged, why_not, recommendation, incidents[], groups[], needs_review, checks}
  appeals      — обращения {id, date, text, intent, location, route, problem_id, incident_id, gid, draft, answer, …}
"""
from __future__ import annotations

import csv
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _read(name):
    with open(DATA / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _first_sentence(t, limit=80):
    import re
    t = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])", t.strip())[0].rstrip(".!")
    return t if len(t) <= limit else t[: limit - 1].rsplit(" ", 1)[0] + "…"


def _reg(reg_id, regs):
    r = regs.get(reg_id or "")
    return {"id": r["regulation_id"], "title": r["title"], "sla": r["sla"], "text": r["text"]} if r else None


def _prec(pr):
    if not pr or not pr.get("found"):
        return None
    return {"id": pr["precedent_id"], "title": pr["title"], "summary": pr.get("summary"), "location": pr["location"],
            "resolution": pr["resolution"], "days": pr["resolved_in_days"], "closed": pr["closed_date"],
            "score": pr["score"], "alternatives": pr.get("alternatives", [])}


def to_ui(res: dict, source: str = "") -> dict:
    from unipulse.answer import load_kb

    deps = {d["department_id"]: d for d in _read("departments.csv")}
    deps.setdefault("UNKNOWN", {"department_id": "UNKNOWN", "name": "Не определено", "responsibility": ""})
    regs = {r["regulation_id"]: r for r in _read("regulations.csv")}
    kb = {p.ref: p for p in load_kb()}
    A = {a["id"]: a for a in res["appeals"]}
    cards = {c["problem_id"]: c for c in res.get("cards", [])}

    def kb_items(ans):
        out = []
        for ref, score in (ans or {}).get("points", [])[:3]:
            p = kb.get(ref)
            if p:
                out.append({"id": ref, "doc": p.doc_id, "title": p.doc_title, "section": p.section, "num": p.point,
                            "text": p.text, "score": score,
                            "cited": ref in (ans.get("citations") or [])})
        return out

    # --- группы очереди: инцидент → остаток проблемы → одиночное обращение ----------------------------
    raw = []
    for p in res["problems"]:
        in_inc = set()
        for inc in p["incidents"]:
            raw.append(("incident", inc["incident_id"], p["problem_id"], inc["appeal_ids"]))
            in_inc |= set(inc["appeal_ids"])
        rp = (cards.get(p["problem_id"]) or {}).get("repeat_after_fix")
        rep_single = set(rp["appeal_ids"]) if rp and not rp["incident_id"] else set()
        for i in sorted(rep_single):   # одиночная жалоба «опять» после ремонта — своя группа, чтобы её было видно
            raw.append(("repeat_single", f"{p['problem_id']}-{i}", p["problem_id"], [i]))
        rest = [i for i in p["appeal_ids"] if i not in in_inc and i not in rep_single]
        if rest:
            raw.append(("problem_rest", p["problem_id"] if not in_inc else f"{p['problem_id']}-R", p["problem_id"], rest))
    for a in res["appeals"]:
        if not a["problem_id"]:
            raw.append(("single", a["id"], "", [a["id"]]))

    groups = []
    for kind, gid, pid, ids in raw:
        ids = sorted(ids, key=lambda i: A[i]["date"] or "")
        apps = [A[i] for i in ids]
        card = cards.get(pid)
        dep = card["department_id"] if card else apps[0]["route"]["department_id"]
        intent = Counter(a["intent"] for a in apps).most_common(1)[0][0]
        first = apps[0]
        times = sorted(a["date"] for a in apps if a["date"])
        inc = next((x for x in (card or {}).get("incidents", []) if x["incident_id"] == gid), None)
        rep = (card or {}).get("repeat_after_fix")
        if card:
            regulation = _reg((card.get("regulation") or {}).get("regulation_id"), regs)
            precedent = _prec(card.get("precedent"))
            title = card["title"] if kind != "incident" or not inc or not inc["places"] else \
                f"{card['title'].split(' — ')[0]} — {', '.join(inc['places'])}"
        else:
            pr = first.get("precedent") or {}
            regulation = _reg(pr.get("regulation_id"), regs)
            precedent = _prec(pr)
            title = _first_sentence(first["text"])
        d = first.get("draft") or {}
        why_not = []
        if card:
            why_not = [{"ref": w["ref"], "text": w["text"], "place": w["place"], "similarity": w["similarity"],
                        "kind": w["kind"], "reason": w["reason"]} for w in card["why_not_merged"]]
        else:
            for b in res.get("blocked", []):
                me = f"single:{first['id']}"
                if me in (b["a"], b["b"]):
                    other = b["b"] if b["a"] == me else b["a"]
                    oid = other.split(":", 1)[1] if other.startswith("single:") else other
                    otext = A[oid]["text"] if oid in A else (cards.get(oid) or {}).get("title", "")
                    why_not.append({"ref": oid, "text": otext, "place": "", "similarity": b["similarity"],
                                    "kind": "другое здание", "reason": b["reason"]})
            why_not = sorted(why_not, key=lambda w: -w["similarity"])[:3]
        groups.append({
            "gid": gid, "kind": kind, "problem_id": pid, "department_id": dep, "intent": intent,
            "title": title, "representative_id": first["id"], "appeal_ids": ids,
            "places": sorted({a["location"]["label"] for a in apps if a["location"]["building"] or a["location"]["room"]}),
            "start": times[0] if times else None, "end": times[-1] if times else None,
            "route_confidence": round(min(a["route"]["confidence"] for a in apps), 2),
            "route_alternatives": first["route"]["alternatives"],
            "regulation": regulation, "precedent": precedent,
            "kb": kb_items(first.get("answer")) if intent in ("question", "request") else [],
            "kb_reference": first.get("kb_reference"),
            "answer_status": (first.get("answer") or {}).get("status"),
            "draft": d.get("shared") or d.get("text", ""), "draft_mode": d.get("mode"),
            "draft_source": d.get("source"), "operator_note": d.get("operator_note", ""),
            "checklist": d.get("checklist", []), "draft_checks": d.get("checks", []),
            "repeat_markers": (inc or {}).get("repeat_markers", []),
            "repeat_of": ({"gid": rep["repeat_of"], "start": rep["earlier_start"], "gap_days": rep["gap_days"],
                           "reason": rep["reason"]}
                          if rep and (rep["incident_id"] == gid if rep["incident_id"] else kind == "repeat_single")
                          else None),
            "why_merged": (card or {}).get("why_merged", []),
            "why_not": why_not,
            "possibly_related": sorted({r for a in apps for r in a["possibly_related"]}),
            "needs_review": bool((card or {}).get("needs_review")) or any(a.get("draft", {}).get("checks") for a in apps),
        })

    gids_of = {}
    for g in groups:
        if g["problem_id"]:
            gids_of.setdefault(g["problem_id"], []).append(g["gid"])

    # --- карточки руководства ------------------------------------------------------------------------
    problems = []
    for c in res.get("cards", []):
        problems.append({
            "problem_id": c["problem_id"], "title": c["title"], "label": c["title"],
            "department_id": c["department_id"], "department_name": c["department_name"], "building": c["building"],
            "size": c["scale"]["appeals"], "n_incidents": c["scale"]["incidents"], "places": c["scale"]["places"],
            "rooms": c["scale"]["rooms"], "period": c["scale"]["period"], "period_days": c["scale"]["period_days"],
            "appeal_ids": c["appeal_ids"], "place_not_specified": c["scale"]["place_not_specified"],
            "quotes": c["quotes"],
            "regulation": _reg((c.get("regulation") or {}).get("regulation_id"), regs),
            "precedent": _prec(c.get("precedent")),
            "repeat": bool(c["repeat_after_fix"]), "repeat_after_fix": c["repeat_after_fix"],
            "history_here": c["history_here"],
            "common_cause": c.get("common_cause"),
            "priority": c["priority"]["score"], "priority_level": c["priority"]["level"], "priority_detail": c["priority"],
            "why_merged": c["why_merged"], "why_not": c["why_not_merged"],
            "recommendation": c["recommendation"], "text_source": c["text_source"],
            "incidents": [{"gid": i["incident_id"], "start": i["start"], "end": i["end"], "n": i["n"],
                           "places": i["places"], "repeat": bool(i.get("repeat_of"))} for i in c["incidents"]],
            "groups": gids_of.get(c["problem_id"], []),
            "needs_review": c["needs_review"], "checks": c["checks"],
        })

    gid_of = {i: g["gid"] for g in groups for i in g["appeal_ids"]}
    appeals = []
    for a in res["appeals"]:
        x = {k: a.get(k) for k in ("id", "date", "text", "intent", "location", "route", "problem_id", "incident_id",
                                   "place_not_specified", "possibly_related", "draft", "answer", "kb_reference",
                                   "precedent")}
        x["gid"] = gid_of[a["id"]]
        appeals.append(x)

    m = res["meta"]
    last = max((a["date"] for a in res["appeals"] if a["date"]), default=None)
    return {
        "meta": {**{k: m.get(k) for k in ("n_appeals", "n_problems", "n_in_problems", "n_possibly_related",
                                          "pii_masked", "intents", "departments", "stage", "no_llm", "llm_sources",
                                          "timings_sec")},
                 "n_groups": len(groups), "n_repeat": sum(p["repeat"] for p in problems),
                 "n_needs_review": sum(p["needs_review"] for p in problems),
                 "n_common_causes": len(res.get("common_causes", [])),
                 "drafts": "шаблон (без LLM)" if m.get("no_llm") else "LLM + проверка кодом, при отказе — шаблон",
                 "source": source, "built": datetime.now().isoformat(timespec="seconds"), "last_appeal": last},
        "departments": [{"id": k, "name": v["name"], "responsibility": v.get("responsibility", "")}
                        for k, v in deps.items()],
        "groups": groups, "problems": problems, "appeals": appeals,
        "common_causes": res.get("common_causes", []),
    }
