"""LLM-извлечение смысла обращения (одна JSON-схема на обращение).

Поля: intent (complaint / question / request / unknown), object, symptom, essence («суть» без места и номеров),
urgency (low / medium / high), repeat (маркер «снова / опять / уже чинили»), department_id (enum справочника).

Зачем «суть»: эмбеддинг сырого текста цепляется за номер аудитории и за упоминания вроде «не смогли зайти
в UComplex» в жалобе на сеть. «Суть» = корневая проблема одной фразой — по ней группировка и маршрут.

Без LLM (или если ответ не прошёл проверку): намерение — правила intent.py, повтор — регулярка, суть — None
(группировка берёт embed.embed_text). Модель видит ТОЛЬКО маскированный текст.

  ex = Extractor(llm);  ex.extract(masked_text) → Extraction;  ex.extract_many(texts) — 4 потока
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from unipulse.intent import rule_intent

PROMPT_VERSION = "extract-v3"   # v2 (T13, 14B): личная ситуация ≠ жалоба; v3: задержка выдачи — жалоба

REPEAT_RE = re.compile(r"(?i)\b(?:снова|опять|ещё\s+раз|повторно|уже\s+(?:чинили|ремонтировали|жаловал\w*|писал\w*)|"
                       r"как\s+и\s+(?:в\s+прошлый\s+раз|\w+\s+назад)|не\s+решен\w*|(?:уже\s+)?(?:второй|третий|в\s+который)\s+раз)\b")
# «до сих пор не перечислили» — не повтор, а «всё ещё не сделано»; повтор после починки требует ещё и более
# раннего инцидента там же (T09) — маркер здесь только кандидат.


@dataclass
class Extraction:
    intent: str
    essence: str | None = None      # «суть» без места; None → группировка по embed_text
    object: str | None = None
    symptom: str | None = None
    urgency: str | None = None
    repeat: bool = False
    department_id: str | None = None
    source: str = "rules"           # rules | cache:<model> | home | local
    error: str = ""

    def to_dict(self):
        return asdict(self)


def build_schema(dept_ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "intent": {"type": "string", "enum": ["complaint", "question", "request", "unknown"]},
            "object": {"type": "string", "maxLength": 80},
            "symptom": {"type": "string", "maxLength": 120},
            "essence": {"type": "string", "minLength": 3, "maxLength": 120},
            "urgency": {"type": "string", "enum": ["low", "medium", "high"]},
            "repeat": {"type": "boolean"},
            "department_id": {"type": "string", "enum": list(dept_ids) + ["UNKNOWN"]},
        },
        "required": ["intent", "object", "symptom", "essence", "urgency", "repeat", "department_id"],
        "additionalProperties": False,
    }


def build_system(departments: list[dict]) -> str:
    deps = "\n".join(f"- {d['department_id']}: {d['name']} — {d['responsibility']}" for d in departments)
    return f"""Ты помогаешь разбирать обращения студентов университета. Отвечай только JSON по схеме.

Поля:
- intent: complaint — жалоба на неисправность или плохую ситуацию (в т. ч. в форме вопроса: «Когда дадут горячую воду?», «Почему задерживают стипендию?»); question — студент хочет узнать порядок или правило («Как оформить академ?», «Можно ли…?»); request — просит что-то сделать или выдать (справку, консультацию, установить программу); unknown — непонятно, о чём.
  Различай: complaint — сломалось или плохо работает то, чем пользуются многие (сеть, здания, столовая, расписание, сервисы), или задерживают выдачу либо выплату (справки, стипендия, матпомощь — обычно касается многих; в том числе в форме вопроса «Сколько можно ждать справку?»). ЛИЧНАЯ ситуация одного студента, которую решают по процедуре, — ошибка в ЕГО оценке или документах, ЕГО вход в личный аккаунт или почту, ЕГО оплата или списание, ЕГО доступ к ресурсу — это request (просит исправить) или question (описывает ситуацию и ждёт, что делать), даже если написано как жалоба.
- object: что сломано или о чём речь, 1–4 слова («Wi-Fi», «отопление», «UComplex», «справка об обучении»).
- symptom: что именно не так, коротко.
- essence: суть одной фразой 3–8 слов — КОРНЕВАЯ проблема, без места, номеров аудиторий и корпусов, имён и дат. Если в жалобе на сеть упоминается, что не открылся UComplex, суть — про сеть («нет подключения к интернету»), а не про UComplex. Если UComplex не работает сам у всех — суть «сбой UComplex». Если обращение о двух проблемах — суть главной, первой.
- urgency: high — срывается учебный процесс или безопасность прямо сейчас; medium — мешает, но терпит; low — пожелание или вопрос.
- repeat: true, если автор говорит, что проблема повторяется после починки или не решена («снова», «опять», «уже чинили», «как и две недели назад»).
- department_id: ровно один отдел, отвечающий за решение; UNKNOWN, если понять нельзя.

Отделы:
{deps}

Не придумывай факты, которых нет в тексте. Плейсхолдеры вида <ФИО>, <ТЕЛЕФОН> не переписывай в ответ."""


EXAMPLES = [
    ("Нет Wi-Fi в ауд. 305 (корпус 3), на паре не смогли зайти в UComplex.",
     {"intent": "complaint", "object": "Wi-Fi", "symptom": "нет подключения", "essence": "нет подключения к интернету",
      "urgency": "high", "repeat": False, "department_id": "IT"}),
    ("Здравствуйте, когда дадут горячую воду в общаге №2? Третий день моемся холодной.",
     {"intent": "complaint", "object": "горячая вода", "symptom": "нет третий день",
      "essence": "нет горячей воды в общежитии", "urgency": "medium", "repeat": False, "department_id": "DORM"}),
    ("Сдал курсовую ещё в мае, а в электронной ведомости до сих пор стоит «не явился».",
     {"intent": "request", "object": "отметка в ведомости", "symptom": "стоит «не явился» вместо оценки",
      "essence": "ошибка в отметке в ведомости", "urgency": "low", "repeat": False, "department_id": "DEK"}),
]


def build_user(text: str) -> str:
    import json
    shots = "\n\n".join(f"Обращение: «{t}»\nОтвет: {json.dumps(a, ensure_ascii=False)}" for t, a in EXAMPLES)
    return f"{shots}\n\nОбращение: «{text}»\nОтвет:"


# Место в сути = конкретный корпус/аудитория/номер. Обобщение «в учебных корпусах» — не место (иначе лишний повтор
# и откат на правила: в логе T13 так отклонялись нормальные ответы 4B).
PLACE_IN_ESSENCE = re.compile(
    r"(?i)\b\d{3}\b|<[А-ЯA-Z]+>|№\s*\d|ауд\.|аудитори\w*\s+\d|корп\.?\s*\d"
    r"|корпус\w*\s*№?\s*\d|\d+\s*-?\w{0,2}\s+корпус"
    r"|\b(?:перв|втор|трет|четв[её]рт|пят|шест|седьм|главн)\w*\s+(?:учебн\w*\s+)?корпус")


def check(data: dict) -> str | None:
    """Проверка кодом: суть без места/номеров/ПДн, поля не пустые."""
    ess = (data.get("essence") or "").strip()
    if not ess:
        return "пустая суть"
    if PLACE_IN_ESSENCE.search(ess):
        return f"в сути осталось место или ПДн: {ess!r}"
    if not (data.get("object") or "").strip():
        return "пустой объект"
    return None


class Extractor:
    def __init__(self, llm=None, departments: list[dict] | None = None):
        from unipulse.router import load_departments
        self.llm = llm
        self.departments = departments or load_departments()
        self.dept_ids = [d["department_id"] for d in self.departments]
        self.schema = build_schema(self.dept_ids)
        self.system = build_system(self.departments)

    def rules(self, text: str, error: str = "") -> Extraction:
        return Extraction(intent=rule_intent(text), repeat=bool(REPEAT_RE.search(text or "")), source="rules",
                          error=error)

    def extract(self, masked_text: str) -> Extraction:
        if self.llm is None:
            return self.rules(masked_text)
        r = self.llm.chat_json("extract", PROMPT_VERSION, self.system, build_user(masked_text), self.schema, check)
        if not r.ok:
            return self.rules(masked_text, r.error)
        d = r.data
        dep = d["department_id"] if d["department_id"] in self.dept_ids else None
        return Extraction(intent=d["intent"], essence=d["essence"].strip(), object=d["object"].strip(),
                          symptom=d["symptom"].strip(), urgency=d["urgency"],
                          # повтор: модель ИЛИ явный маркер в тексте (регулярка надёжна, модель — для перефразировок)
                          repeat=bool(d["repeat"]) or bool(REPEAT_RE.search(masked_text)),
                          department_id=dep, source=r.source)

    def extract_many(self, texts: list[str], workers: int | None = None) -> list[Extraction]:
        if self.llm is None:
            return [self.rules(t) for t in texts]
        return self.llm.map(self.extract, texts, workers=workers)


def essence_text(ex: Extraction, fallback: str) -> str:
    """Текст для эмбеддинга: «суть LLM. текст без места», иначе только текст без места (embed.embed_text).
    Одна суть слишком грубая: «не грузится видео в курсе», «не приходит код» и «ошибка 502» → все «сбой UComplex»
    (dev, 14B: P 75 % при любом пороге ≤ 86 %). Суть + текст: P 100 % / R 66 % при пороге group.LLM_THRESHOLD."""
    return f"{ex.essence}. {fallback}" if ex.essence else fallback
