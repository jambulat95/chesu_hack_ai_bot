"""Намерение правилами (режим без LLM): complaint / question / request / unknown.

Главная задача здесь — НЕ пустить в группировку явные информационные вопросы («можно ли…», «как оформить…»,
«куда обращаться…»), которые склеиваются между собой по шаблону. Вопрос-жалоба («Когда дадут горячую воду?»,
«Почему задерживают стипендию?») остаётся жалобой: это часть проблемы. Полное намерение — LLM в T11.

Оценка: .venv/bin/python -m unipulse.intent
"""
from __future__ import annotations

import re

QUESTION = re.compile(
    r"(?i)(?:^|[.!?]\s*|,\s*)(?:можно\s+ли|как\s+(?:мне\s+)?(?:получить|оформить|заказать|записаться|подать|"
    r"восстановить|перевестись|перейти|сменить|продлить|выбрать|узнать|оплатить|попасть|подключиться|"
    r"сдать|закрепить|изменить|взять|найти)|где\s+(?:можно\s+)?(?:получить|взять|узнать|найти|посмотреть)|"
    r"куда\s+(?:обращаться|обратиться|идти|подавать|писать)|какие\s+(?:документы|нужны)|"
    r"положен[аоы]?\s+ли|будет\s+ли|есть\s+ли|нужн[аоы]?\s+ли|могу\s+ли|кому\s+(?:писать|обращаться)|"
    r"сколько\s+(?:стоит|раз|дней)|в\s+какие\s+сроки|до\s+какого\s+числа|что\s+нужно|"
    r"к\s+кому\s+(?:обращаться|обратиться|идти)|что\s+(?:мне\s+)?делать\s*\?|какой\s+порядок)")
REQUEST = re.compile(
    r"(?i)(?:^|[.!?]\s*)(?:просим\s+добавить|прошу\s+(?:поставить|выдать|установить|предоставить|закрепить|перевести|разрешить|"
    r"оформить|подготовить|выдать|продлить|изменить|исправить|добавить)|продлите|выдайте|"
    r"нужна\s+справка|нужна\s+копия|хочу\s+(?:перевестись|оформить|получить|сменить|записаться))")
VAGUE = re.compile(r"(?i)^(?:помогите|разберитесь|сделайте\s+что-нибудь|ничего\s+не\s+работает|всё\s+плохо|"
                   r"кому\s+писать)")


def rule_intent(text: str) -> str:
    t = re.sub(r"(?i)^(?:здравствуйте|добрый\s+(?:день|вечер)|доброе\s+утро)[!,.]?\s*", "", (text or "").strip())
    if len(t) < 60 and VAGUE.search(t):
        return "unknown"
    if QUESTION.search(t):
        return "question"
    if REQUEST.search(t):
        return "request"
    return "complaint"


def _main():
    import csv
    from collections import Counter
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    gold = {r["id"]: r for r in csv.DictReader(open(root / "data/appeals_dev_gold.csv", encoding="utf-8"))}
    rows = list(csv.DictReader(open(root / "data/appeals_dev.csv", encoding="utf-8")))
    pred = {r["id"]: rule_intent(r["text"]) for r in rows}
    acc = sum(pred[i] == gold[i]["intent"] for i in pred) / len(pred)
    lost = [i for i in pred if gold[i]["problem_id"] and pred[i] != "complaint"]
    print(f"accuracy {acc:.1%};  жалоб из проблем, ошибочно выкинутых из группировки: {len(lost)} {lost}")
    print("ошибки:", Counter((gold[i]["intent"], pred[i]) for i in pred if pred[i] != gold[i]["intent"]).most_common())
    for r in rows:
        if pred[r["id"]] != gold[r["id"]]["intent"]:
            print(f"  {r['id']} {gold[r['id']]['intent']}→{pred[r['id']]}  {r['text'][:80]}")


if __name__ == "__main__":
    _main()
