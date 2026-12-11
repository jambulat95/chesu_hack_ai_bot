"""Карточки системных проблем для руководства (T15).

Карточка строится из фактов пайплайна; текст (название, рекомендация) — шаблон из этих же фактов, LLM только
переписывает его по-человечески и проверяется кодом. Каждая связь — гипотеза с обоснованием:
  почему объединили     — средняя/минимальная похожесть сути, одно здание, отдел, период, сколько приклеено без места;
  почему НЕ объединили  — (1) запрет по зданию: похожие кластеры в других зданиях (group.blocked);
                          (2) то же место: обращения/кластеры в той же аудитории или здании — средняя попарная
                              похожесть (как в группировке) ниже порога → «другая суть» (ловушка «проектор в 305»
                              ≠ «нет сети в 305»); выше порога → честная причина: другой отдел или разрыв во времени;
                          (3) «возможно связано»: обращения без места с двумя кандидатами — в масштаб не входят.
Повтор после починки:  маркер «снова / опять / уже чинили» у инцидента и более ранний инцидент той же проблемы
                       в том же месте. Отдельно history_here: в этом же месте есть закрытый прецедент из архива
                       (аудитория = аудитория, иначе здание = здание) — подсказка, на приоритет не влияет.
Возможна общая причина (T06b): похожие проблемы в РАЗНЫХ зданиях не склеиваются (запрет по зданию), но если у них
                       одна суть (средняя похожесть ≥ порога группировки), один отдел и одновременные всплески
                       (инциденты из ≥ 2 обращений, начала в пределах CONCURRENT_DAYS) — отдельная гипотеза
                       «возможна общая причина» со ссылками на карточки. Масштабы не суммируются, карточки не меняются.
Приоритет = объём × свежесть × охват × повтор (компоненты сохраняются — видно, откуда число).
Проверка кодом: ID существуют, цитаты дословно есть в исходнике, отдел из справочника, прецедент и регламент
существуют; не прошло → needs_review + список замечаний.

Самопроверка: .venv/bin/python -m unipulse.cards [--split dev] [--llm N]
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

PROMPT_VERSION = "card-v1"   # проверка check() не входит в ключ кэша: старые ответы перепроверяются
SAME_PLACE_MAX = 3          # сколько «то же место, другая суть» показывать
BLOCKED_MAX = 3
FRESH_DAYS = 30.0           # свежесть: 1 — сегодня, 0 — месяц назад и старше
PRIORITY_HIGH, PRIORITY_MED = 15.0, 6.0
CONCURRENT_DAYS = 3.0       # общая причина: всплески в разных зданиях начались не дальше чем через 3 дня
REPEAT_RE = re.compile(r"(?i)\b(?:снова|опять|ещё\s+раз|еще\s+раз|повторно|уже\s+(?:чинили|ремонтировали|жаловал\w*|писал\w*)"
                       r"|как\s+и\s+(?:в\s+прошлый\s+раз|\w+\s+назад)|(?:второй|третий|в\s+который)\s+раз)\b")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
ID_RE = re.compile(r"\b(?:PR-\d{3}|REG-[A-Z]+-\d{2}|A-\d{4}|KB-[A-Z]+-\d{2})\b")
PII_RE = re.compile(r"<(?:ФИО|ТЕЛЕФОН|EMAIL|ЗАЧЁТКА|ГРУППА|ДОКУМЕНТ)>|@|\+7")


def _read(name):
    with open(DATA / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _dt(s):
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(s)[:19], fmt)
        except ValueError:
            continue
    return None


def _first_sentence(t: str, n: int = 90) -> str:
    t = re.split(r"(?<=[.!?])\s", t.strip(), maxsplit=1)[0].strip(" .!?")
    t = t[:1].upper() + t[1:]
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def _place_key(loc: dict) -> tuple[str, str]:
    return loc.get("building") or "", loc.get("room") or ""


def build_cards(result: dict, V: np.ndarray, params, extractions=None, llm=None) -> list[dict]:
    """params — group.Params: порог и штрафы, чтобы «почему НЕ объединили» считалось так же, как группировка."""
    threshold = params.threshold
    appeals = result["appeals"]
    pos = {a["id"]: k for k, a in enumerate(appeals)}
    deps = {d["department_id"]: d for d in _read("departments.csv")}
    precs = {p["precedent_id"]: p for p in _read("precedents.csv")}
    regs = {r["regulation_id"]: r for r in _read("regulations.csv")}
    dates = [_dt(a["date"]) for a in appeals]
    now = max(d for d in dates if d)

    # кластеры для «почему НЕ объединили»: проблемы + одиночные жалобы
    units = {p["problem_id"]: [pos[i] for i in p["appeal_ids"]] for p in result["problems"]}
    for k, a in enumerate(appeals):
        if not a["problem_id"] and a["intent"] == "complaint":
            units[f"single:{a['id']}"] = [k]

    # все инциденты (≥ 2 обращений) — для повтора после починки МЕЖДУ проблемами: ранний всплеск и «опять» через
    # две недели могут разойтись по разным проблемам только из-за штрафа за разрыв во времени
    all_incs = []
    for q in result["problems"]:
        for inc in q["incidents"]:
            ks = [pos[i] for i in inc["appeal_ids"]]
            ds = sorted(d for d in (dates[k] for k in ks) if d)
            if len(ks) >= 2 and ds:
                all_incs.append({"problem_id": q["problem_id"], "incident_id": inc["incident_id"], "ks": ks,
                                 "dep": q["department_id"], "_start": ds[0],
                                 "start": ds[0].strftime("%Y-%m-%d %H:%M"),
                                 "_rk": {_place_key(appeals[k]["location"]) for k in ks
                                         if appeals[k]["location"]["building"]}})

    def at_same_place(x, inc):
        """та же аудитория; или то же здание, если у нового аудитория не указана"""
        return bool(x["_rk"] & inc["_rk"] or {b for b, _ in x["_rk"]} & {b for b, _ in inc["_rk"]}
                    and not any(r for _, r in inc["_rk"]))

    tday = np.array([d.timestamp() / 86400 if d else np.nan for d in dates])
    tday = np.where(np.isnan(tday), np.nanmedian(tday), tday)
    dep_of = np.array([a["route"]["department_id"] for a in appeals])

    def num(x):
        """2 знака, но 3 — если при округлении совпадает с порогом («0.62 ниже порога 0.62» выглядит как ошибка)."""
        return f"{x:.3f}" if round(x, 2) == round(threshold, 2) and x != threshold else f"{x:.2f}"

    def avg_sim(a, b):
        return float((V[a] @ V[b].T).mean())

    def penalties(a, b):
        """Средние штрафы группировки между двумя наборами: (за время, за разные отделы)."""
        gap = np.abs(tday[a][:, None] - tday[b][None, :])
        tp = params.time_penalty * float(np.minimum(gap / params.time_scale, 1.0).mean())
        dp = params.dept_penalty * float((dep_of[a][:, None] != dep_of[b][None, :]).mean())
        return tp, dp

    def places_label(labels):
        labels = sorted(set(labels))
        rooms_ = [x for x in labels if "ауд." in x]
        keep = [x for x in labels if "ауд." in x or not any(r.startswith(x + ",") for r in rooms_)]
        return ", ".join(keep[:3])

    def unit_label(u):
        if u.startswith("single:"):
            i = u.split(":", 1)[1]
            return {"ref": u, "ids": [i], "text": appeals[pos[i]]["text"], "place": appeals[pos[i]]["location"]["label"]}
        p = next(x for x in result["problems"] if x["problem_id"] == u)
        return {"ref": u, "ids": p["appeal_ids"][:5], "text": p["representative_text"], "place": places_label(p["places"])}

    cards = []
    for p in result["problems"]:
        ms = units[p["problem_id"]]
        located = [k for k in ms if appeals[k]["id"] not in p["place_not_specified_ids"]] or ms
        M = V[ms] @ V[ms].T
        iu = np.triu_indices(len(ms), 1)
        sims = M[iu] if len(ms) > 1 else np.array([1.0])
        t = sorted(d for d in (dates[k] for k in ms) if d)
        span = (t[-1] - t[0]).days if t else 0
        rooms = sorted({appeals[k]["location"]["room"] for k in located if appeals[k]["location"]["room"]})

        # --- инциденты и повтор после починки -----------------------------------------------------------
        incs = []
        for inc in p["incidents"]:
            ks = [pos[i] for i in inc["appeal_ids"]]
            ds = sorted(d for d in (dates[k] for k in ks) if d)
            places = sorted({appeals[k]["location"]["label"] for k in ks if appeals[k]["location"]["building"]})
            rks = {_place_key(appeals[k]["location"]) for k in ks if appeals[k]["location"]["building"]}
            marker = [appeals[k]["id"] for k in ks if REPEAT_RE.search(appeals[k]["text"])
                      or (extractions is not None and extractions[k].repeat and extractions[k].source != "rules")]
            incs.append({"incident_id": inc["incident_id"], "appeal_ids": inc["appeal_ids"], "n": len(ks),
                         "start": ds[0].strftime("%Y-%m-%d %H:%M") if ds else None,
                         "end": ds[-1].strftime("%Y-%m-%d %H:%M") if ds else None,
                         "places": places, "_rk": rks, "_start": ds[0] if ds else None, "repeat_markers": marker})
        incs.sort(key=lambda x: x["_start"] or now)
        # Одиночная жалоба с маркером повтора (не попала в инцидент из ≥ 2) — тоже кандидат: первая жалоба
        # «опять не работает» после ремонта и есть самый ранний сигнал (живое обращение на демо — именно такое).
        in_inc = {i for x in incs for i in x["appeal_ids"]}
        singles = []
        for k in ms:
            a = appeals[k]
            if a["id"] in in_inc or not a["location"]["building"]:
                continue
            if REPEAT_RE.search(a["text"]) or (extractions is not None and extractions[k].repeat
                                               and extractions[k].source != "rules"):
                singles.append({"incident_id": "", "appeal_ids": [a["id"]], "n": 1, "single": True,
                                "start": dates[k].strftime("%Y-%m-%d %H:%M") if dates[k] else None,
                                "places": [a["location"]["label"]], "_rk": {_place_key(a["location"])},
                                "_start": dates[k], "repeat_markers": [a["id"]]})
        repeat = None
        units_t = sorted(incs + singles, key=lambda x: x["_start"] or now)
        for k, inc in enumerate(units_t):
            if not inc["repeat_markers"] or k == 0:
                continue
            same = [x for x in units_t[:k] if not x.get("single") and at_same_place(x, inc)]
            if same:
                prev = same[-1]
                gap = (inc["_start"] - prev["_start"]).days if inc["_start"] and prev["_start"] else None
                inc["repeat_of"] = prev["incident_id"]
                repeat = {"incident_id": inc["incident_id"], "appeal_ids": inc["appeal_ids"],
                          "repeat_of": prev["incident_id"],
                          "earlier_start": prev["start"], "gap_days": gap, "places": inc["places"],
                          "marker_ids": inc["repeat_markers"],
                          "reason": f"в {places_label(inc['places']) or 'том же месте'} снова жалуются "
                                    f"(«снова/опять» в {', '.join(inc['repeat_markers'][:3])}), "
                                    f"хотя там уже был инцидент {prev['incident_id']} от {prev['start'][:10]}"
                                    + (f" ({gap} дн. назад)" if gap is not None else "")}
        if repeat is None:
            # ранний инцидент в ДРУГОЙ проблеме: тот же отдел, то же место, суть похожа (порог группировки без
            # штрафа за время — разрыв во времени и есть «после починки»)
            for inc in sorted(units_t, key=lambda x: x["_start"] or now, reverse=True):
                if not inc["repeat_markers"] or not inc["_start"]:
                    continue
                iks = [pos[i] for i in inc["appeal_ids"]]
                cands = [x for x in all_incs if x["problem_id"] != p["problem_id"] and x["dep"] == p["department_id"]
                         and x["_start"] < inc["_start"] and at_same_place(x, inc) and avg_sim(iks, x["ks"]) >= threshold]
                if not cands:
                    continue
                prev = max(cands, key=lambda x: x["_start"])
                sim = avg_sim(iks, prev["ks"])
                gap = (inc["_start"] - prev["_start"]).days
                inc["repeat_of"] = prev["incident_id"]
                repeat = {"incident_id": inc["incident_id"], "appeal_ids": inc["appeal_ids"],
                          "repeat_of": prev["incident_id"], "repeat_of_problem": prev["problem_id"],
                          "earlier_start": prev["start"], "gap_days": gap, "places": inc["places"],
                          "marker_ids": inc["repeat_markers"],
                          "reason": f"в {places_label(inc['places']) or 'том же месте'} снова жалуются "
                                    f"(«снова/опять» в {', '.join(inc['repeat_markers'][:3])}), хотя там уже был "
                                    f"похожий инцидент {prev['incident_id']} от {prev['start'][:10]} ({gap} дн. назад, "
                                    f"карточка {prev['problem_id']}, похожесть {sim:.2f}); в одну проблему не сведены "
                                    f"из-за разрыва во времени"}
                break
        pr = p.get("precedent") or {}
        history_here = None
        if pr.get("found") and pr.get("location"):
            pb, _, prest = pr["location"].partition(",")
            proom = re.search(r"ауд\.\s*(\S+)", prest)
            pb = pb.strip()
            mine = {_place_key(appeals[k]["location"]) for k in located if appeals[k]["location"]["building"]}
            ok = (pb, proom.group(1)) in mine if proom else pb in {b for b, _ in mine}
            if ok:
                history_here = {"precedent_id": pr["precedent_id"], "closed_date": pr["closed_date"],
                                "location": pr["location"],
                                "reason": f"здесь же ({pr['location']}) уже закрывали похожий случай "
                                          f"{pr['precedent_id']} {pr['closed_date']}: «{pr['resolution']}»"}
        for inc in incs:
            inc.pop("_rk"), inc.pop("_start")

        # --- цитаты: представитель + самые непохожие на него из разных мест/инцидентов ------------------
        rep = pos[p["representative_id"]]
        order = [rep] + sorted((k for k in ms if k != rep), key=lambda k: float(V[k] @ V[rep]))
        quotes, seen_t, seen_pl = [], set(), set()
        for k in order:
            a = appeals[k]
            pl = a["location"]["label"]
            if a["text"] in seen_t or (pl in seen_pl and len(quotes) and len(seen_pl) < len(p["places"])):
                continue
            seen_t.add(a["text"])
            seen_pl.add(pl)
            quotes.append({"id": a["id"], "text": a["text"], "place": pl})
            if len(quotes) == 3:
                break

        # --- почему объединили / почему НЕ объединили ----------------------------------------------------
        why = [f"одна суть: средняя похожесть {float(sims.mean()):.2f}, минимальная {float(sims.min()):.2f} "
               f"(порог слияния {threshold:.2f})"]
        if p["building"]:
            why.append(f"одно здание: {p['building']} (в кластере не больше одного известного здания)")
        else:
            why.append("место не указано или проблема общая (без здания): склейка только по сути и времени")
        why.append(f"один отдел: {deps.get(p['department_id'], {}).get('name', p['department_id'])}")
        why.append(f"период {span} дн. (штраф за разрыв во времени учтён)")
        if p["place_not_specified_ids"]:
            why.append(f"без места приклеено {len(p['place_not_specified_ids'])} обращ. — только при явном отрыве "
                       f"лучшего кандидата")

        why_not = []
        for b in result.get("blocked", []):
            if p["problem_id"] in (b["a"], b["b"]):
                other = b["b"] if b["a"] == p["problem_id"] else b["a"]
                if other in units:
                    why_not.append({**unit_label(other), "similarity": b["similarity"], "kind": "другое здание",
                                    "reason": f"похожая суть ({b['similarity']:.2f}), но {b['reason']} — "
                                              f"запрет объединения разных зданий"})
        why_not.sort(key=lambda x: -x["similarity"])
        why_not = why_not[:BLOCKED_MAX]
        my_rooms = {_place_key(appeals[k]["location"]) for k in located if appeals[k]["location"]["room"]}
        my_b = p["building"]
        same_place = []
        for u, ums in units.items():
            if u == p["problem_id"]:
                continue
            urk = {_place_key(appeals[k]["location"]) for k in ums if appeals[k]["location"]["building"]}
            shared_room = my_rooms & {x for x in urk if x[1]}
            shared_b = my_b and my_b in {b for b, _ in urk}
            if not (shared_room or shared_b):
                continue
            s = avg_sim(ums, ms)
            where = ", ".join(f"{b}, ауд. {r}" for b, r in sorted(shared_room)) if shared_room else my_b
            if s < threshold:
                kind, why_s = "то же место, другая суть", (f"то же место ({where}), но другая суть: похожесть "
                                                           f"{num(s)} ниже порога {threshold:.2f} — место не причина объединять")
            else:
                tp, dp = penalties(ums, ms)
                adj = s - tp - dp
                parts = ([f"разрыв во времени −{tp:.2f}"] if tp >= 0.005 else []) + \
                        ([f"разные отделы −{dp:.2f}"] if dp >= 0.005 else [])
                if adj < threshold and parts:
                    kind = "то же место, другое время" if tp >= dp else "то же место, другой отдел"
                    why_s = (f"то же место ({where}), похожесть {num(s)}, но со штрафами ({', '.join(parts)}) "
                             f"{num(adj)} — ниже порога {threshold:.2f}; если это та же проблема — объединить вручную")
                else:
                    kind = "то же место, кандидат на объединение"
                    why_s = (f"то же место ({where}), похожесть {s:.2f} (со штрафами {adj:.2f}) — на уровне порога, "
                             f"автоматически не объединено; проверить вручную")
            same_place.append({**unit_label(u), "similarity": round(s, 3), "kind": kind, "_room": bool(shared_room), "_size": len(ums),
                               "reason": why_s})
        # сначала та же аудитория, затем самые крупные проблемы в этом месте — с ними путаница вероятнее всего
        # (демо: «проектор в 305» — первым объяснение про сеть в 305, а не про соседний одиночный случай)
        same_place.sort(key=lambda x: (not x["_room"], -x["_size"], -x["similarity"]))
        for x in same_place:
            x.pop("_room"), x.pop("_size")
        why_not += same_place[:SAME_PLACE_MAX]
        maybe = [a["id"] for a in appeals if p["problem_id"] in a.get("possibly_related", [])]
        if maybe:
            why_not.append({"ref": "possibly_related", "ids": maybe, "kind": "возможно связано",
                            "text": appeals[pos[maybe[0]]]["text"], "place": "место не указано", "similarity": None,
                            "reason": f"{len(maybe)} обращ. без места похожи и на эту, и на другую проблему — "
                                      f"не присоединены, в масштаб не входят"})

        # --- приоритет -----------------------------------------------------------------------------------
        fresh = max(0.0, 1 - (now - t[-1]).days / FRESH_DAYS) if t else 0.0
        coverage = 1 + 0.25 * max(len(rooms) - 1, 0)
        rep_k = 1.5 if repeat else 1.0
        score = round(p["size"] * (0.5 + fresh) * coverage * rep_k, 1)
        level = "высокий" if score >= PRIORITY_HIGH else "средний" if score >= PRIORITY_MED else "низкий"

        dep = deps.get(p["department_id"], {})
        reg = regs.get(pr.get("regulation_id") or "")
        facts = {
            "department": dep.get("name", p["department_id"]),
            "building": p["building"], "size": p["size"], "n_incidents": len(incs), "rooms": rooms,
            "period_days": span, "precedent": {k: pr.get(k) for k in ("precedent_id", "title", "location", "resolution",
                                                                       "resolved_in_days", "closed_date")}
            if pr.get("found") else None,
            "regulation": {"regulation_id": reg["regulation_id"], "title": reg["title"], "sla": reg["sla"]} if reg else None,
            "repeat": bool(repeat),
        }
        if extractions is not None:
            ess = Counter(extractions[k].essence for k in ms if extractions[k].essence and extractions[k].source != "rules")
            facts["essence"] = ess.most_common(1)[0][0] if ess else None
        card = {
            "problem_id": p["problem_id"],
            "title": template_title(p, appeals[rep], facts),
            "department_id": p["department_id"],
            "department_name": dep.get("name", p["department_id"]),
            "building": p["building"],
            "scale": {"appeals": p["size"], "incidents": len(incs), "places": p["places"], "rooms": rooms,
                      "period": p["period"], "period_days": span,
                      "place_not_specified": len(p["place_not_specified_ids"])},
            "appeal_ids": p["appeal_ids"],
            "quotes": quotes,
            "incidents": incs,
            "precedent": pr or None,
            "regulation": facts["regulation"],
            "repeat_after_fix": repeat,
            "history_here": history_here,
            "priority": {"score": score, "level": level, "volume": p["size"], "freshness": round(fresh, 2),
                         "coverage": coverage, "repeat": rep_k,
                         "formula": "обращений × (0.5 + свежесть) × охват × повтор"},
            "why_merged": why,
            "why_not_merged": why_not,
            "recommendation": template_recommendation(facts, repeat, history_here, rooms),
            "text_source": "template",
        }
        card["checks"] = verify(card, appeals, pos, deps, precs, regs)
        card["needs_review"] = bool(card["checks"])
        cards.append(card)

    if llm is not None:
        polish(cards, llm)
    cards.sort(key=lambda c: -c["priority"]["score"])
    return cards


def common_causes(cards: list[dict], appeals: list[dict], V: np.ndarray, threshold: float) -> list[dict]:
    """Гипотезы «возможна общая причина»: пары карточек → компоненты связности. Карточкам добавляется ссылка
    card["common_cause"] (или None). Склейки нет: масштаб каждой карточки прежний."""
    pos = {a["id"]: k for k, a in enumerate(appeals)}

    def gap_text(d):
        m = round(d * 1440)
        return f"{m} мин" if m < 60 else f"{m // 60} ч" if m < 1440 else f"{d:.1f} дн.".replace(".0 ", " ")

    def bursts(c):
        return [(datetime.strptime(i["start"], "%Y-%m-%d %H:%M"), i) for i in c["incidents"] if i["n"] >= 2 and i["start"]]

    edges = {}
    for x in range(len(cards)):
        for y in range(x + 1, len(cards)):
            a, b = cards[x], cards[y]
            if not (a["building"] and b["building"]) or a["building"] == b["building"] \
                    or a["department_id"] != b["department_id"]:
                continue
            sim = float((V[[pos[i] for i in a["appeal_ids"]]] @ V[[pos[i] for i in b["appeal_ids"]]].T).mean())
            if sim < threshold:
                continue
            pairs = [(abs((ta - tb).total_seconds()) / 86400, ia, ib) for ta, ia in bursts(a) for tb, ib in bursts(b)]
            pairs = [q for q in pairs if q[0] <= CONCURRENT_DAYS]
            if pairs:
                gap, ia, ib = min(pairs, key=lambda q: q[0])
                edges[(x, y)] = {"similarity": round(sim, 3), "gap_days": round(gap, 2), "gap_days_exact": gap,
                                 "incidents": [ia["incident_id"], ib["incident_id"]],
                                 "starts": [ia["start"], ib["start"]]}
    # компоненты связности
    parent = list(range(len(cards)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for x, y in edges:
        parent[find(x)] = find(y)
    comps = {}
    for x, y in edges:
        comps.setdefault(find(x), set()).update((x, y))

    out = []
    for c in cards:
        c["common_cause"] = None
    for members in sorted(comps.values(), key=lambda m: -sum(cards[i]["scale"]["appeals"] for i in m)):
        ms = sorted(members, key=lambda i: -cards[i]["scale"]["appeals"])
        cs = [cards[i] for i in ms]
        ev = [{"problem_ids": [cards[x]["problem_id"], cards[y]["problem_id"]], **e}
              for (x, y), e in edges.items() if x in members]
        buildings = [c["building"] for c in cs]
        start = min(s for e in ev for s in e["starts"])
        sim_min = min(e["similarity"] for e in ev)
        conf = "средняя" if len(cs) >= 3 else "низкая"
        hid = f"H{len(out) + 1:02d}"
        # шаблонное название: «суть — место» (LLM-название часто вписывает место внутрь фразы); место — отдельно
        head = (cs[0].get("template_title") or cs[0]["title"]).split(" — ")[0]
        reason = (f"похожая суть в разных зданиях ({', '.join(buildings)}): средняя похожесть "
                  f"{', '.join(f'{e['similarity']:.2f}' for e in ev)} (порог группировки {threshold:.2f}), один отдел — "
                  f"{cs[0]['department_name']}; всплески начались почти одновременно: "
                  + "; ".join(f"{e['incidents'][0]} {e['starts'][0]} и {e['incidents'][1]} {e['starts'][1]} "
                              f"(разница {gap_text(e['gap_days_exact'])})" for e in ev)
                  + ". Карточки не объединены: разные здания объединять нельзя, общая причина — только гипотеза")
        h = {
            "hypothesis_id": hid,
            "title": f"Возможна общая причина: {head[:1].lower() + head[1:]} — {', '.join(buildings)}",
            "problem_ids": [c["problem_id"] for c in cs],
            "buildings": buildings,
            "department_id": cs[0]["department_id"], "department_name": cs[0]["department_name"],
            "appeals_total": sum(c["scale"]["appeals"] for c in cs),
            "since": start,
            "confidence": conf,
            "evidence": ev,
            "reason": reason,
            "recommendation": (f"{cs[0]['department_name']}: проверить общую для зданий инфраструктуру или поставщика "
                               f"(сбои в зданиях {', '.join(buildings)} начались с разницей не больше "
                               f"{gap_text(max(e['gap_days_exact'] for e in ev))}). Если причина общая — вести как одну задачу; "
                               f"если нет — закрыть гипотезу, карточки остаются раздельными."),
            "similarity_min": sim_min,
        }
        for e in ev:
            e.pop("gap_days_exact")
        out.append(h)
        for c in cs:
            c["common_cause"] = {"hypothesis_id": hid, "title": h["title"], "confidence": conf,
                                 "other_problem_ids": [x for x in h["problem_ids"] if x != c["problem_id"]],
                                 "reason": reason}
    return out


# ---------------------------------------------------------------- шаблоны


def template_title(p, rep_appeal, facts) -> str:
    base = facts.get("essence") or _first_sentence(rep_appeal.get("text_for_embedding") or rep_appeal["text"], 70)
    base = base[:1].upper() + base[1:]
    return f"{base} — {p['building']}" if p["building"] else base


def template_recommendation(facts, repeat, history_here, rooms) -> str:
    out = [f"Ответственный отдел: {facts['department']}."]
    if facts["regulation"]:
        out.append(f"По регламенту «{facts['regulation']['title']}»: {facts['regulation']['sla']}.")
    pr = facts["precedent"]
    if pr:
        where = f", {pr['location']}" if pr.get("location") else ""
        out.append(f"Похожий закрытый случай {pr['precedent_id']} «{pr['title']}» ({pr['closed_date']}{where}): "
                   f"{pr['resolution']}; решён за {pr['resolved_in_days']} дн.")
    else:
        out.append("Похожих закрытых случаев в архиве нет — решение за отделом; после закрытия добавить случай в архив.")
    if len(rooms) > 1:
        out.append(f"Затронуто аудиторий: {len(rooms)} в одном здании — проверить общую причину (оборудование этажа или корпуса), "
                   f"а не каждую аудиторию отдельно.")
    if repeat:
        out.append(f"Повтор после починки ({repeat['places'][0] if repeat['places'] else 'то же место'}): "
                   f"проверить, устранена ли причина, а не симптом.")
    elif history_here:
        out.append(f"В этом месте уже закрывали {history_here['precedent_id']} ({history_here['closed_date']}) — "
                   f"проверить, не та же ли причина.")
    return " ".join(out)


# ---------------------------------------------------------------- проверка кодом


def verify(card, appeals, pos, deps, precs, regs) -> list[str]:
    issues = []
    missing = [i for i in card["appeal_ids"] if i not in pos]
    if missing:
        issues.append(f"несуществующие ID: {missing}")
    for q in card["quotes"]:
        if q["id"] not in pos or q["text"] not in appeals[pos[q["id"]]]["text"]:
            issues.append(f"цитата не дословна: {q['id']}")
    if card["department_id"] not in deps:
        issues.append(f"отдел не из справочника: {card['department_id']}")
    pr = card.get("precedent") or {}
    if pr.get("found") and pr.get("precedent_id") not in precs:
        issues.append(f"несуществующий прецедент: {pr.get('precedent_id')}")
    if card["regulation"] and card["regulation"]["regulation_id"] not in regs:
        issues.append(f"несуществующий регламент: {card['regulation']['regulation_id']}")
    for w in card["why_not_merged"]:
        bad = [i for i in w["ids"] if i not in pos]
        if bad:
            issues.append(f"«почему НЕ объединили» ссылается на несуществующие ID: {bad}")
    return issues


# ---------------------------------------------------------------- LLM: название и рекомендация из фактов карточки

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 5, "maxLength": 80},
        "recommendation": {"type": "string", "minLength": 20, "maxLength": 600},
    },
    "required": ["title", "recommendation"],
    "additionalProperties": False,
}

SYSTEM = """Ты пишешь для руководства университета карточку системной проблемы по обращениям студентов. Отвечай только JSON.
title — название проблемы 3–8 слов: что не так и где (здание, если оно есть в фактах). Без номеров обращений.
recommendation — 2–4 предложения: кому передать, что сделать и в какой срок. Только из фактов: срок — из регламента, способ решения — из прецедента; если прецедента нет, так и скажи. Если отмечен повтор — предложи проверить причину, а не симптом.
Нельзя: придумывать сроки, числа, названия, ID; обещать результат; упоминать людей."""


def _facts_for_llm(c) -> dict:
    return {"черновое_название": c["title"], "отдел": c["department_name"], "здание": c["building"] or None,
            "обращений": c["scale"]["appeals"], "инцидентов": c["scale"]["incidents"],
            "аудитории": c["scale"]["rooms"], "период_дней": c["scale"]["period_days"],
            "цитаты": [q["text"] for q in c["quotes"]],
            "регламент": c["regulation"], "прецедент": c["precedent"] if (c["precedent"] or {}).get("found") else None,
            "повтор_после_починки": (c["repeat_after_fix"] or {}).get("reason") or (c["history_here"] or {}).get("reason"),
            "черновая_рекомендация": c["recommendation"]}


def make_check(facts: dict):
    import json
    blob = json.dumps(facts, ensure_ascii=False)
    nums = {x.replace(",", ".") for x in NUM_RE.findall(blob)}
    ids = set(ID_RE.findall(blob))

    def check(d):
        text = d["title"] + " " + d["recommendation"]
        extra = [x for x in NUM_RE.findall(ID_RE.sub(" ", text)) if x.replace(",", ".") not in nums]
        if extra:
            return f"числа не из фактов: {extra}"
        bad = [x for x in ID_RE.findall(text) if x not in ids]
        if bad:
            return f"ID не из фактов: {bad}"
        if PII_RE.search(text):
            return "ПДн в тексте"
        if not facts.get("повтор_после_починки") and re.search(r"(?i)повтор|снова|опять", text):
            return "упомянут повтор, которого нет в фактах"
        return None

    return check


def polish(cards, llm):
    import json

    def one(c):
        f = _facts_for_llm(c)
        return llm.chat_json("card", PROMPT_VERSION, SYSTEM, json.dumps(f, ensure_ascii=False, indent=1), SCHEMA,
                             make_check(f))

    for c, r in zip(cards, llm.map(one, cards)):
        if r.ok:
            c["template_title"], c["template_recommendation"] = c["title"], c["recommendation"]
            c["title"], c["recommendation"] = r.data["title"].strip(), r.data["recommendation"].strip()
            c["text_source"] = r.source
        elif r.error:
            c["llm_error"] = r.error


# ---------------------------------------------------------------- самопроверка


def _main():
    import argparse
    import json

    from unipulse.io import load_appeals
    from unipulse.pipeline import run

    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--show", type=int, default=3)
    a = ap.parse_args()
    res = run(load_appeals(DATA / f"appeals_{a.split}.csv"), stage="location", log=lambda *x: None)
    cards = res["cards"]
    print(f"карточек {len(cards)}; требуют проверки {sum(c['needs_review'] for c in cards)}; "
          f"повтор после починки {sum(bool(c['repeat_after_fix']) for c in cards)}; "
          f"«здесь же уже закрывали» {sum(bool(c['history_here']) for c in cards)}; "
          f"с «почему НЕ объединили» {sum(bool(c['why_not_merged']) for c in cards)}; "
          f"«возможна общая причина» {len(res['common_causes'])}")
    for h in res["common_causes"]:
        print(json.dumps(h, ensure_ascii=False, indent=1))
    for c in cards[:a.show]:
        print(json.dumps({k: c[k] for k in ("problem_id", "title", "priority", "scale", "repeat_after_fix",
                                            "history_here", "why_merged", "why_not_merged", "recommendation",
                                            "checks")}, ensure_ascii=False, indent=1)[:3500])


if __name__ == "__main__":
    _main()
