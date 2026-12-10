"""Готовит данные для веб-интерфейса из результата пайплайна.

    .venv/bin/python scripts/build_ui_data.py [--result out/result_dev_location.json] [--out web/data/demo.js]

Пишет `window.UNIPULSE_DATA = {...}` (работает и с file://, без сервера).

Временный адаптер до T14 / T14b / T15 / T15a: регламент, прецедент и пункты базы знаний
подбираются эмбеддингами, черновики ответов и рекомендации — шаблоны из этих же фактов
(режим без LLM). Когда появятся `precedents.py`, `answer.py`, `cards.py`, `drafts.py`,
адаптер берёт их результат вместо своих эвристик. Только маскированный текст.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from unipulse.embed import Embedder  # noqa: E402

REPEAT = re.compile(r"(?i)\b(снова|опять|ещё раз|еще раз|уже чинили|второй раз|третий раз|как и .{0,20}назад|не решена|не решили)")
PRECEDENT_MIN = 0.55   # ниже — «прецедентов не найдено»
PREC_PLACE_BONUS = 0.08
KB_TOP = 3


def read_csv(name):
    with open(ROOT / "data" / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_kb():
    """data/kb/*.md → пункты {id, doc, title, section, num, text}."""
    items = []
    for p in sorted((ROOT / "data" / "kb").glob("*.md")):
        lines = p.read_text(encoding="utf-8").splitlines()
        title = lines[0].lstrip("# ").replace(" (демо)", "").strip()
        dept, section = "", ""
        for ln in lines:
            if ln.startswith("- отдел:"):
                dept = ln.split(":", 1)[1].strip()
            elif ln.startswith("## "):
                section = re.sub(r"^\d+\.\s*", "", ln[3:]).strip()
            else:
                m = re.match(r"^(\d+\.\d+)\.\s+(.*)", ln)
                if m:
                    items.append({"id": f"{p.stem} п. {m.group(1)}", "doc": p.stem, "dept": dept, "title": title,
                                  "section": section, "num": m.group(1), "text": m.group(2).strip()})
    return items


def fmt_dt(s):
    try:
        return datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return None


def first_sentence(t, limit=80):
    t = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])", t.strip())[0].rstrip(".!")
    return t if len(t) <= limit else t[: limit - 1].rsplit(" ", 1)[0] + "…"


def plural(n, one, few, many):
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return one
    if 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        return few
    return many


def build(result_path: Path) -> dict:
    res = json.loads(result_path.read_text(encoding="utf-8"))
    deps = {d["department_id"]: d for d in read_csv("departments.csv")}
    deps["UNKNOWN"] = {"department_id": "UNKNOWN", "name": "Не определено", "responsibility": ""}
    regs, precs, kb = read_csv("regulations.csv"), read_csv("precedents.csv"), read_kb()
    A = {a["id"]: a for a in res["appeals"]}
    emb = Embedder()

    def vec(texts):
        return emb.encode(list(texts), save=False)

    Vreg = vec(f"{r['title']}. {r['text']}" for r in regs)
    Vprec = vec(f"{p['title']}. {p['summary']}" for p in precs)
    Vkb = vec(f"{k['title']}. {k['section']}. {k['text']}" for k in kb)
    Vapp = vec(a["text_for_embedding"] for a in res["appeals"])
    row = {a["id"]: i for i, a in enumerate(res["appeals"])}

    def centroid(ids):
        v = Vapp[[row[i] for i in ids]].mean(axis=0)
        return v / (np.linalg.norm(v) or 1)

    def medoid(ids):
        if len(ids) == 1:
            return ids[0]
        M = Vapp[[row[i] for i in ids]]
        return ids[int(np.argmax((M @ M.T).mean(axis=1)))]

    def min_sim(ids):
        if len(ids) < 2:
            return None
        M = Vapp[[row[i] for i in ids]]
        return round(float((M @ M.T).min()), 2)

    def best_reg(v, dep):
        idx = [i for i, r in enumerate(regs) if r["department_id"] == dep]
        if not idx:
            return None
        i = max(idx, key=lambda j: float(Vreg[j] @ v))
        r = regs[i]
        return {"id": r["regulation_id"], "title": r["title"], "sla": r["sla"], "text": r["text"],
                "score": round(float(Vreg[i] @ v), 2)}

    def best_prec(v, dep, buildings=()):
        """Похожесть + бонус, если прецедент был в том же здании (место — факт, а не эмбеддинг)."""
        idx = [i for i, p in enumerate(precs) if p["department_id"] == dep]
        if not idx:
            return None

        def score(j):
            loc = precs[j]["location"]
            return float(Vprec[j] @ v) + (PREC_PLACE_BONUS if loc and any(b and loc.startswith(b) for b in buildings) else 0)

        i = max(idx, key=score)
        s = score(i)
        if s < PRECEDENT_MIN:
            return None
        p = precs[i]
        return {"id": p["precedent_id"], "title": p["title"], "location": p["location"], "resolution": p["resolution"],
                "days": p["resolved_in_days"], "closed": p["closed_date"], "score": round(s, 2)}

    def kb_hits(v, dep):
        sims = Vkb @ v + np.array([0.03 if k["dept"] == dep else 0 for k in kb])
        out = []
        for i in np.argsort(-sims)[:KB_TOP]:
            k = kb[int(i)]
            out.append({**{x: k[x] for x in ("id", "doc", "title", "section", "num", "text")},
                        "score": round(float(sims[i]), 2)})
        return out

    # --- Группы очереди: инцидент → остаток проблемы → одиночное обращение ---------------------
    groups = []
    prob_of = {}
    for p in res["problems"]:
        in_inc = set()
        for k, inc in enumerate(p["incidents"]):
            groups.append({"gid": inc["incident_id"], "problem_id": p["problem_id"], "ids": inc["appeal_ids"]})
            in_inc |= set(inc["appeal_ids"])
        rest = [i for i in p["appeal_ids"] if i not in in_inc]
        if rest:
            groups.append({"gid": p["problem_id"] if not in_inc else f"{p['problem_id']}-R",
                           "problem_id": p["problem_id"], "ids": rest})
        for i in p["appeal_ids"]:
            prob_of[i] = p["problem_id"]
    for a in res["appeals"]:
        if not a["problem_id"]:
            groups.append({"gid": a["id"], "problem_id": "", "ids": [a["id"]]})

    blocked_by = defaultdict(list)
    for b in res["blocked"]:
        for x, y in ((b["a"], b["b"]), (b["b"], b["a"])):
            blocked_by[x].append({"other": y, "similarity": b["similarity"], "reason": b["reason"]})

    def other_label(ref):
        if ref.startswith("single:"):
            a = A[ref.split(":", 1)[1]]
            return {"ref": a["id"], "text": a["text"], "place": a["location"]["label"]}
        p = next((p for p in res["problems"] if p["problem_id"] == ref), None)
        if p:
            return {"ref": ref, "text": p["representative_text"], "place": p["building"] or "место не указано",
                    "size": p["size"]}
        return {"ref": ref, "text": "", "place": ""}

    out_groups = []
    by_problem = defaultdict(list)
    for g in groups:
        ids = sorted(g["ids"], key=lambda i: A[i]["date"])
        apps = [A[i] for i in ids]
        dep = Counter(a["route"]["department_id"] for a in apps).most_common(1)[0][0]
        intent = Counter(a["intent"] for a in apps).most_common(1)[0][0]
        v = centroid(ids)
        rep = A[medoid(ids)]
        places = sorted({a["location"]["label"] for a in apps if a["location"]["building"]})
        times = [t for t in (fmt_dt(a["date"]) for a in apps) if t]
        conf = round(min(a["route"]["confidence"] for a in apps), 2)
        item = {
            "gid": g["gid"], "problem_id": g["problem_id"], "department_id": dep, "intent": intent,
            "title": first_sentence(rep["text"]), "representative_id": rep["id"],
            "places": places, "start": min(times).isoformat(timespec="minutes") if times else None,
            "end": max(times).isoformat(timespec="minutes") if times else None,
            "appeal_ids": ids, "route_confidence": conf,
            "route_alternatives": apps[0]["route"]["alternatives"],
            "min_similarity": min_sim(ids),
            "regulation": best_reg(v, dep) if intent == "complaint" else None,
            "precedent": best_prec(v, dep, {a["location"]["building"] for a in apps}) if intent == "complaint" else None,
            "kb": kb_hits(v, dep) if intent in ("question", "request") else [],
            "repeat_markers": [a["id"] for a in apps if REPEAT.search(a["text"])],
            "possibly_related": sorted({r for a in apps for r in a["possibly_related"]}),
        }
        refs = [f"single:{i}" for i in ids] + ([g["problem_id"]] if g["problem_id"] else [])
        seen, why_not = set(), []
        for r in refs:
            for b in sorted(blocked_by.get(r, []), key=lambda x: -x["similarity"]):
                if b["other"] in seen or b["other"] in refs:
                    continue
                seen.add(b["other"])
                why_not.append({**other_label(b["other"]), "similarity": b["similarity"], "reason": b["reason"]})
        item["why_not"] = why_not[:3]
        out_groups.append(item)
        if g["problem_id"]:
            by_problem[g["problem_id"]].append(item)

    # Повтор: маркер «снова/опять» + более ранний инцидент той же проблемы (гипотеза, проверяет человек)
    for pid, gs in by_problem.items():
        gs.sort(key=lambda x: x["start"] or "")
        for k, g in enumerate(gs):
            if g["repeat_markers"] and k > 0:
                # раньше в том же месте (аудитория / здание), иначе — последний ранний инцидент проблемы
                same = [x for x in gs[:k] if set(x["places"]) & set(g["places"])]
                prev = (same or gs[:k])[-1]
                g["repeat_of"] = {"gid": prev["gid"], "start": prev["start"], "end": prev["end"],
                                  "places": prev["places"], "n": len(prev["appeal_ids"])}

    for g in out_groups:
        g["draft"] = draft(g, deps)

    # --- Проблемы для руководства ---------------------------------------------------------------
    last = max(t for t in (fmt_dt(a["date"]) for a in res["appeals"]) if t)
    problems = []
    for p in res["problems"]:
        gs = by_problem[p["problem_id"]]
        v = centroid(p["appeal_ids"])
        reg, prec = best_reg(v, p["department_id"]), best_prec(v, p["department_id"], {p["building"]})
        end = fmt_dt(p["period"][1]) if p["period"] else last
        fresh = max(0.0, 1 - (last - end).days / 30)
        repeat = any("repeat_of" in g for g in gs)
        priority = round(p["size"] * (0.5 + fresh) * (1 + 0.25 * max(len(p["places"]) - 1, 0)) * (1.5 if repeat else 1), 1)
        quotes, seen_t = [], set()
        for i in [p["representative_id"]] + p["appeal_ids"]:
            t = A[i]["text"]
            if t not in seen_t:
                seen_t.add(t)
                quotes.append({"id": i, "text": t})
            if len(quotes) == 3:
                break
        problems.append({
            "problem_id": p["problem_id"], "department_id": p["department_id"], "building": p["building"],
            "title": first_sentence(p["representative_text"]), "size": p["size"],
            "groups": [g["gid"] for g in gs], "n_incidents": len(p["incidents"]),
            "places": p["places"], "period": p["period"], "appeal_ids": p["appeal_ids"],
            "place_not_specified_ids": p["place_not_specified_ids"], "quotes": quotes,
            "regulation": reg, "precedent": prec, "repeat": repeat, "priority": priority,
            "min_similarity": min_sim(p["appeal_ids"]),
            "why_not": dedup_why_not(w for g in gs for w in g["why_not"]),
            "recommendation": recommendation(p, reg, prec, repeat, deps),
            "label": topic_label([A[i]["text"] for i in p["appeal_ids"]], deps[p["department_id"]], p["building"],
                                 first_sentence(p["representative_text"])),
            "incidents": [{"gid": g["gid"], "start": g["start"], "end": g["end"], "n": len(g["appeal_ids"]),
                           "places": g["places"], "repeat": "repeat_of" in g} for g in gs],
        })
    problems.sort(key=lambda x: -x["priority"])

    appeals = [{k: a[k] for k in ("id", "date", "text", "intent", "location", "route", "problem_id", "incident_id",
                                 "place_not_specified", "possibly_related")} for a in res["appeals"]]
    gid_of = {i: g["gid"] for g in out_groups for i in g["appeal_ids"]}
    for a in appeals:
        a["gid"] = gid_of[a["id"]]

    return {
        "meta": {**{k: res["meta"][k] for k in ("n_appeals", "n_problems", "n_in_problems", "n_possibly_related",
                                                "pii_masked", "intents", "departments", "stage", "no_llm")},
                 "source": result_path.name, "built": datetime.now().isoformat(timespec="minutes"),
                 "drafts": "шаблон (без LLM)", "last_appeal": last.isoformat(timespec="minutes")},
        "departments": [{"id": k, "name": v["name"], "responsibility": v.get("responsibility", "")}
                        for k, v in deps.items()],
        "groups": out_groups, "problems": problems, "appeals": appeals,
    }


TOPIC_NAMES = {"wi-fi": "Wi-Fi", "вайфай": "Wi-Fi", "ucomplex": "UComplex", "общага": "Общежитие", "скуд": "СКУД",
               "эбс": "ЭБС", "матпомощь": "Материальная помощь", "академ": "Академический отпуск"}


def topic_label(texts, dep, building, fallback):
    """Короткое имя проблемы без LLM: самое частое ключевое слово отдела в её текстах + здание.
    Только слова из справочника отделов и место — ничего не выдумывается."""
    kws = [k.strip() for k in dep.get("keywords", "").split(";") if k.strip()]
    low = [t.lower() for t in texts]
    hits = Counter({k: sum(k in t for t in low) for k in kws})
    kw, n = hits.most_common(1)[0] if hits else ("", 0)
    if n < max(2, len(texts) // 3):
        topic = " ".join(fallback.split()[:5]).rstrip(",.") + ("…" if len(fallback.split()) > 5 else "")
    else:
        topic = TOPIC_NAMES.get(kw, kw[:1].upper() + kw[1:])
    return f"{topic} · {building}" if building else topic


def dedup_why_not(items, k=3):
    out, seen = [], set()
    for w in sorted(items, key=lambda w: -w["similarity"]):
        if w["ref"] not in seen:
            seen.add(w["ref"])
            out.append(w)
    return out[:k]


def draft(g, deps):
    """Черновик ответа на группу (шаблон, T15a без LLM). Цифры и сроки — только из регламента."""
    n, dep = len(g["appeal_ids"]), deps[g["department_id"]]["name"]
    place = f" ({', '.join(g['places'])})" if g["places"] else ""
    if g["department_id"] == "UNKNOWN":
        return ("Здравствуйте! Спасибо за обращение. Мы уточняем, какой отдел им займётся, "
                "и вернёмся с ответом. Если можете, опишите подробнее, что случилось и где.")
    if g["intent"] in ("question", "request"):
        if not g["kb"]:
            return "Здравствуйте! В положениях ответа на этот вопрос нет, передаём специалисту отдела."
        k = g["kb"][0]
        return (f"Здравствуйте! По положению «{k['title']}», п. {k['num']}: {k['text']} "
                f"Если остались вопросы, напишите нам.")
    sla = f" По регламенту «{g['regulation']['title']}»: {g['regulation']['sla'].lower()}." if g["regulation"] else ""
    if n > 1:
        text = (f"Здравствуйте! Эта проблема нам известна{place}: по ней уже {n} "
                f"{plural(n, 'обращение', 'обращения', 'обращений')}. Заявка передана: {dep}.{sla}")
    else:
        text = f"Здравствуйте! Ваше обращение передано: {dep}.{sla}"
    if g.get("repeat_of"):
        text += " Сбой повторился после прошлого ремонта, заявка отмечена как повторная."
    if not g["places"] and g["department_id"] in ("IT", "AHCH", "DORM"):
        text += " Уточните, пожалуйста, корпус и аудиторию — так мы быстрее найдём причину."
    return text + " Спасибо, что сообщили."


def recommendation(p, reg, prec, repeat, deps):
    parts = []
    if repeat:
        parts.append("Сбой повторился после ремонта: проверить причину глубже, чем в прошлый раз")
    if prec:
        parts.append(f"по прецеденту {prec['id']} ({prec['title'].lower()}): {prec['resolution'].lower()}")
    if reg:
        parts.append(f"срок по {reg['id']}: {reg['sla'].lower()}")
    if not parts:
        parts.append(f"передать: {deps[p['department_id']]['name']}")
    s = "; ".join(parts)
    return s[0].upper() + s[1:] + "."


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--result", default=str(ROOT / "out" / "result_dev_location.json"))
    ap.add_argument("--out", default=str(ROOT / "web" / "data" / "demo.js"))
    a = ap.parse_args()
    data = build(Path(a.result))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("window.UNIPULSE_DATA = " + json.dumps(data, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"{out}: групп {len(data['groups'])}, проблем {len(data['problems'])}, обращений {len(data['appeals'])}, "
          f"{out.stat().st_size // 1024} КБ")


if __name__ == "__main__":
    main()
