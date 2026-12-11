"""Черновик ответа на КАЖДОЕ обращение для оператора отдела (T15a). Никуда не отправляется: оператор правит и отвечает.

Режимы:
  known     — обращение в известной группе (проблема из ≥ 2 обращений): «мы уже знаем об этой проблеме, ею занимается
              <отдел>, обычно устраняем за <срок из регламента>»; общая часть — один раз на группу (инцидент, иначе
              проблема), в обращение подставляется просьба уточнить место, если его нет;
  single    — одиночная жалоба: передали в отдел, срок из регламента простыми словами;
Тон — как пишет оператор: коротко и по-человечески. Внутренняя кухня (число обращений, название регламента, коды пунктов
базы знаний) студенту не показывается — она в панели оператора «На чём основан ответ».
  answer    — вопрос или просьба: ответ из базы знаний (answer.py) со ссылками на пункты; personal → чек-лист оператору;
  no_answer — в положениях ответа нет: честно «передали специалисту»;
  unknown   — отдел не определён: нейтральный ответ + просьба описать подробнее.
Без LLM — шаблон из тех же фактов. LLM (если есть) переписывает только ОБЩУЮ часть группы — вызовов столько,
сколько групп, а не обращений.
Проверка кодом: нет ПДн, числа — только из фактов (регламент, прецедент, N, номера мест), нет обещаний дат
(«завтра», «к понедельнику», «гарантируем»), длина ≤ MAX_LEN; не прошло → шаблон (LLM) или флаг (шаблон).

Самопроверка: .venv/bin/python -m unipulse.drafts [--split dev] [--show 6]
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

PROMPT_VERSION = "draft-v4"   # v4: тон оператора — без числа обращений и названий регламентов
MAX_LEN = 600
NEEDS_PLACE = {"IT", "AHCH", "DORM", "SEC"}   # без места этим отделам трудно найти причину — просим уточнить
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
PII_RE = re.compile(r"<(?:ФИО|ТЕЛЕФОН|EMAIL|ЗАЧЁТКА|ГРУППА|ДОКУМЕНТ)>|@|\+7|\b8\s?\(?9\d\d")
PROMISE_RE = re.compile(r"(?i)\b(?:завтра|сегодня|послезавтра|к\s+(?:понедельнику|вторнику|среде|четвергу|пятнице|"
                        r"выходным|концу\s+недели)|гарантир\w*|обязательно\s+(?:почин|исправ|решим|сделаем)\w*|"
                        r"в\s+ближайш\w+\s+(?:час|день|дни))\b")
GREETING = "Здравствуйте!"
THANKS = "Спасибо, что сообщили."


def plural(n, one, few, many):
    n = abs(n) % 100
    if 11 <= n % 100 <= 14:
        return many
    return one if n % 10 == 1 else few if 2 <= n % 10 <= 4 else many


def _deps():
    with open(DATA / "departments.csv", encoding="utf-8") as f:
        return {r["department_id"]: r for r in csv.DictReader(f)}


def _regs():
    with open(DATA / "regulations.csv", encoding="utf-8") as f:
        return {r["regulation_id"]: r for r in csv.DictReader(f)}


_GEN = {"час": "часа", "часа": "часов", "минута": "минуты", "минуты": "минут", "день": "дня", "дня": "дней",
        "рабочий": "рабочего", "рабочих": "рабочих"}


def _gen(x: str) -> str:
    """«1 рабочий день» → «1 рабочего дня», «4 часа» → «4 часов» (для «в течение / до»)."""
    return " ".join(_GEN.get(w, w) for w in x.split())


def _sla_sentence(reg) -> str:
    """Срок из регламента простыми словами; без регламента — без обещаний."""
    fallback = " Сообщим, как только будет результат."
    if not reg:
        return fallback
    parts = {m.group(1).lower(): m.group(2).strip()
             for m in re.finditer(r"(?i)(устранение|восстановление|реакция|рассмотрение|сверка|срок|ответ|решение|выдача)"
                                  r"\s+(\d+[^,]*)", reg["sla"])}
    if "устранение" in parts or "восстановление" in parts:
        return f" Обычно такие неполадки устраняем за {parts.get('устранение') or parts['восстановление']}."
    if "реакция" in parts:
        return f" Специалисты возьмутся за это в течение {_gen(parts['реакция'])}."
    for k in ("рассмотрение", "сверка", "срок", "ответ", "решение", "выдача"):
        if k in parts:
            return f" Обычно на это уходит до {_gen(parts[k])}."
    return fallback


KB_CODE_RE = re.compile(r"\s*\((?:см\.\s*)?KB-[A-Z]+-\d{2}[^)]*\)")


def _for_student(text: str) -> str:
    """Убирает коды пунктов «(KB-DEK-03 п. 1.1)» — ссылки видит оператор в «На чём основан ответ»."""
    return re.sub(r"\s+([.,;])", r"\1", KB_CODE_RE.sub("", text)).strip()


# ---------------------------------------------------------------- проверка кодом


def allowed_numbers(*texts) -> set[str]:
    out = set()
    for t in texts:
        out |= {x.replace(",", ".") for x in NUM_RE.findall(t or "")}
    return out


def check_text(text: str, allowed: set[str]) -> list[str]:
    issues = []
    if PII_RE.search(text):
        issues.append("ПДн или контакт в черновике")
    extra = [x for x in NUM_RE.findall(text) if x.replace(",", ".") not in allowed]
    if extra:
        issues.append(f"числа не из фактов: {extra}")
    if PROMISE_RE.search(text):
        issues.append(f"обещание срока не из регламента: «{PROMISE_RE.search(text).group(0)}»")
    if len(text) > MAX_LEN:
        issues.append(f"длиннее {MAX_LEN} символов ({len(text)})")
    return issues


# ---------------------------------------------------------------- LLM: общая часть группы

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string", "minLength": 40, "maxLength": MAX_LEN}},
    "required": ["text"],
    "additionalProperties": False,
}
SYSTEM = """Ты оператор университета и отвечаешь студенту в чате. Перепиши черновик своими словами — коротко и по-человечески, как пишет живой сотрудник (2–3 предложения, на «вы»). Отвечай только JSON {"text": ...}.
Сохрани смысл черновика: что о проблеме уже знаем, какой отдел ею занимается, срок (если он есть в черновике — с тем же числом), отметку о повторе после ремонта (только если она есть).
Нельзя: добавлять факты, сроки, даты, числа, имена, телефоны, просьбы что-то уточнить; упоминать, сколько людей обратилось, названия регламентов и документов; обещать, что всё решат «скоро» или к какому-то времени; канцелярит («ваше обращение зарегистрировано», «в установленном порядке»).
Начни с «Здравствуйте!»."""


def polish_shared(llm, shared: dict) -> dict:
    """shared: group_key → {"text", "allowed"}; возвращает group_key → (text, source, error)."""
    keys = list(shared)

    def one(k):
        s = shared[k]
        allowed = s["allowed"]

        def check(d):
            iss = check_text(d["text"], allowed)
            if ("повтор" in s["text"].lower()) != ("повтор" in d["text"].lower()):
                iss.append("отметка о повторе потеряна или добавлена без основания")
            lost = sorted(set(NUM_RE.findall(s["text"])) - set(NUM_RE.findall(d["text"])))
            if lost:
                iss.append(f"потеряны числа черновика: {lost}")   # 4B: «ауд. 305» → «ауд. 3»
            if re.search(r"(?i)уточн|подскаж", d["text"]) and not re.search(r"(?i)уточн|подскаж", s["text"]):
                iss.append("добавлена просьба уточнить — её подставляет код, если места нет")
            return "; ".join(iss) or None

        return llm.chat_json("draft", PROMPT_VERSION, SYSTEM, f"Черновик: {s['text']}", SCHEMA, check)

    out = {}
    for k, r in zip(keys, llm.map(one, keys)):
        out[k] = (r.data["text"].strip(), r.source, "") if r.ok else (None, "template", r.error)
    return out


# ---------------------------------------------------------------- сборка


def build_drafts(result: dict, llm=None) -> dict[str, dict]:
    """→ {appeal_id: draft}. draft = {mode, text, operator_note, checklist, group_key, shared, source, checks}."""
    deps, regs = _deps(), _regs()
    appeals = result["appeals"]
    cards = {c["problem_id"]: c for c in result.get("cards", [])}
    probs = {p["problem_id"]: p for p in result.get("problems", [])}

    drafts, shared = {}, {}
    for a in appeals:
        dep_id = a["route"]["department_id"]
        dep = deps.get(dep_id, {}).get("name", dep_id)
        place = a["location"]["label"] if a["location"]["building"] or a["location"]["room"] else ""
        no_place = not a["location"]["building"] and not a["location"]["room"]
        d = {"mode": "", "text": "", "operator_note": "", "checklist": [], "group_key": "", "shared": "",
             "source": "template", "checks": []}

        if dep_id == "UNKNOWN" or dep_id not in deps:
            d["mode"] = "unknown"
            d["text"] = (f"{GREETING} Спасибо за обращение. Мы уточняем, какой отдел им займётся, и вернёмся с ответом. "
                         f"Если можете, опишите подробнее, что случилось и где.")
            d["operator_note"] = "Отдел не определён — выберите отдел вручную."
        elif a["intent"] in ("question", "request"):
            ans = a.get("answer") or {}
            st = ans.get("status")
            if st == "no_answer":
                d["mode"] = "no_answer"
                d["text"] = (f"{GREETING} Спасибо за вопрос. Готового ответа в положениях нет, поэтому передали его "
                             f"специалисту — он ответит вам.")
                d["operator_note"] = "Ответа в базе знаний нет — нужен специалист отдела."
            elif st in ("answer", "personal"):
                d["mode"] = "answer"
                body = _for_student(ans["text"])
                d["text"] = f"{GREETING} {body}" if not body.startswith("Здравствуйте") else body
                d["checklist"] = ans.get("checklist", [])
                d["source"] = ans.get("source", "template")
                d["operator_note"] = ("Личный вопрос: проверьте данные студента по чек-листу." if st == "personal"
                                      else f"Ответ по пунктам: {', '.join(ans.get('citations', []))} — проверьте по ссылкам.")
            elif st == "retrieved" and ans.get("citations"):
                d["mode"] = "answer"
                p = ans["points"][0][0] if ans.get("points") else ans["citations"][0]
                txt = re.search(r"«(.+?)» \((.+?)\)\.", ans["text"])
                body = txt.group(1).rstrip(".") + "." if txt else _for_student(ans["text"])  # пункт — у оператора
                d["text"] = f"{GREETING} {body} Если остались вопросы — напишите нам."
                d["operator_note"] = (f"Без LLM: подставлен ближайший пункт ({p}) — проверьте, отвечает ли он на вопрос; "
                                      f"если нет — передайте специалисту.")
            else:
                d["mode"] = "single"
                d["text"] = f"{GREETING} {THANKS} Передали ваше обращение — им займётся {dep}.{_sla_sentence(None)}"
        else:
            pid = a["problem_id"]
            card = cards.get(pid)
            reg = None
            if card and card.get("regulation"):
                reg = regs.get(card["regulation"]["regulation_id"])
            elif (a.get("precedent") or {}).get("regulation_id"):
                reg = regs.get(a["precedent"]["regulation_id"])
            if pid and probs.get(pid, {}).get("size", 1) > 1:
                n = probs[pid]["size"]
                rep = (card or {}).get("repeat_after_fix")
                rep_single = bool(rep and not rep["incident_id"] and a["id"] in rep.get("appeal_ids", []))
                gkey = a["incident_id"] or (a["id"] if rep_single else pid)
                inc = next((x for x in (card or {}).get("incidents", []) if x["incident_id"] == a["incident_id"]), None)
                is_rep = rep_single or bool(rep and inc and inc["incident_id"] == rep["incident_id"])
                if rep_single:
                    inc = {"incident_id": "", "appeal_ids": [a["id"]], "places": rep["places"]}
                # студенту — без числа обращений и названия регламента: это видит оператор
                text = f"{GREETING} {THANKS} Мы уже знаем об этой проблеме, ею занимается {dep}.{_sla_sentence(reg)}"
                if is_rep:
                    text += " Видим, что неполадка повторилась после ремонта, — передали это специалистам с пометкой."
                if gkey not in shared:
                    shared[gkey] = {"text": text, "allowed": allowed_numbers(text)}
                d.update(mode="known", group_key=gkey, shared=text, text=text)
                d["operator_note"] = (f"Группа {gkey}: общий ответ для {len(inc['appeal_ids']) if inc else n} обращ. — "
                                      f"можно одобрить для всех.")
            else:
                d["mode"] = "single"
                d["text"] = f"{GREETING} {THANKS} Передали ваше обращение — им займётся {dep}.{_sla_sentence(reg)}"
                pr = a.get("precedent") or {}
                if pr.get("found"):
                    d["operator_note"] = (f"Похожий закрытый случай {pr['precedent_id']} «{pr['title']}»: {pr['resolution']} "
                                          f"(похожесть {pr['score']:.2f} — проверьте, тот ли случай).")
            if a.get("kb_reference"):
                k = a["kb_reference"]
                d["operator_note"] = (d["operator_note"] + " " if d["operator_note"] else "") + \
                    f"Справка: {k['cite']} — «{k['text']}»."
            if no_place and dep_id in NEEDS_PLACE and d["mode"] in ("known", "single"):
                d["clarify"] = " Уточните, пожалуйста, корпус и аудиторию — так мы быстрее найдём причину."
        drafts[a["id"]] = d

    # LLM переписывает общую часть групп (один вызов на группу)
    if llm is not None and shared:
        pol = polish_shared(llm, shared)
        for d in drafts.values():
            if d["mode"] == "known":
                txt, src, err = pol.get(d["group_key"], (None, "template", ""))
                if txt:
                    d["text"], d["shared"], d["source"] = txt, txt, src
                elif err:
                    d["llm_error"] = err

    # личная часть + проверка кодом
    for a in appeals:
        d = drafts[a["id"]]
        if d.pop("clarify", None):
            d["text"] = d["text"].rstrip() + " Уточните, пожалуйста, корпус и аудиторию — так мы быстрее найдём причину."
        reg_text = ""
        card = cards.get(a["problem_id"])
        if card and card.get("regulation"):
            reg_text = card["regulation"]["sla"] + " " + card["regulation"]["title"]
        ans = a.get("answer") or {}
        facts = " ".join([reg_text, a["location"]["label"], json.dumps(ans.get("points", []), ensure_ascii=False),
                          ans.get("text", ""), json.dumps((a.get("precedent") or {}), ensure_ascii=False),
                          " ".join(r["sla"] + " " + r["title"] for r in regs.values() if r["department_id"] ==
                                   a["route"]["department_id"])])
        allowed = allowed_numbers(facts, str(probs.get(a["problem_id"], {}).get("size", "")),
                                  " ".join(card["scale"]["places"]) if card else "")
        d["checks"] = check_text(d["text"], allowed)
    return drafts


# ---------------------------------------------------------------- самопроверка


def _main():
    import argparse
    from collections import Counter

    from unipulse.io import load_appeals
    from unipulse.pipeline import run

    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--show", type=int, default=6)
    a = ap.parse_args()
    res = run(load_appeals(DATA / f"appeals_{a.split}.csv"), stage="location", log=lambda *x: None)
    ds = {x["id"]: x["draft"] for x in res["appeals"]}
    print(f"черновиков {len(ds)} из {len(res['appeals'])}; режимы {dict(Counter(d['mode'] for d in ds.values()))}; "
          f"общих частей (групп) {len({d['group_key'] for d in ds.values() if d['group_key']})}; "
          f"с замечаниями проверки {sum(bool(d['checks']) for d in ds.values())}; "
          f"макс. длина {max(len(d['text']) for d in ds.values())}")
    for d in [d for d in ds.values() if d["checks"]][:5]:
        print("  ! ", d["checks"], d["text"][:120])
    seen = set()
    for x in res["appeals"]:
        d = x["draft"]
        if d["mode"] in seen:
            continue
        seen.add(d["mode"])
        print(f"\n[{d['mode']}] {x['id']} {x['route']['department_id']}: {x['text'][:90]}\n  → {d['text']}"
              + (f"\n  оператору: {d['operator_note']}" if d["operator_note"] else ""))


if __name__ == "__main__":
    _main()
