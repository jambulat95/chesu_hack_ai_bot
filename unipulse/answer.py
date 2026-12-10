"""Ответ на вопрос или просьбу по базе знаний data/kb (автоматизация рутины операторов).

Поиск:  эмбеддинги пунктов «Документ. Раздел. Текст пункта», буст отдела маршрутизатора, топ-5 пунктов.
LLM:    по найденным пунктам решает одно из трёх и пишет только из них:
          answer    — ответ студенту со ссылками «KB-FIN-01 п. 2.2»;
          personal  — ответ зависит от данных студента (долг, надбавка) → чек-лист оператору + срок из пункта;
          no_answer — в пунктах ответа нет → «в регламентах ответа нет, нужен специалист».
        Порогом похожести «нет ответа» не отделить (T00.6: у вопросов без ответа до 0.60, с ответом от 0.49) —
        поэтому решает модель, а код проверяет.
Проверка кодом: ссылки только на выданные пункты, все числа ответа есть в цитируемых пунктах, нет ПДн и
        плейсхолдеров; не прошло → 1 повтор (в llm.py) → «не знаю»-фолбэк по правилам ниже.
Без LLM: топ-1 пункт дословно + «уточните у оператора» (status=retrieved): «не знаю» без модели не определяем,
        честно показываем ближайший пункт как подсказку оператору, а не как ответ.

Оценка поиска: .venv/bin/python -m unipulse.answer [--split dev] [--llm N]   (N — сколько вопросов прогнать через LLM)
"""
from __future__ import annotations

import csv
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "data" / "kb"

PROMPT_VERSION = "answer-v2"
TOP_K = 5
DEPT_BOOST = 0.03      # пункт из отдела, куда ушло обращение; dev: без него путаются FIN/DEK справки
KB_REF_THRESHOLD = 0.65  # жалобе прикрепляем справочный пункт (для оператора и черновика), если похожесть ≥ порога;
                         # dev: 21/238 жалоб, пункты по делу (стипендия → сроки выплаты, справка → срок выдачи)
CITE_RE = re.compile(r"(KB-[A-Z]+-\d{2})[\s,]*(?:п\.|пункт)?\s*(\d+\.\d+)")
DOC_RE = re.compile(r"KB-[A-Z]+-\d{2}")
# Модель сама признаёт, что пункты об этом молчат, но всё равно «отвечает» (4B: «кошек нельзя, п. 2.1 не упоминает
# животных») — это выдумка со ссылкой; код переводит такой ответ в «не знаю».
ABSENT_RE = re.compile(r"(?i)не\s+(?:упом[ия]н|указан|предусмотрен|оговорен|описан|регламентир|сказано|говорится)"
                       r"|(?:нет|отсутству\w*)\s+(?:в\s+)?(?:положени|пункт|информаци|сведени)")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
PII_RE = re.compile(r"<(?:ФИО|ТЕЛЕФОН|EMAIL|ЗАЧЁТКА|ГРУППА|ДОКУМЕНТ)>|@|\+7|\b8\s?\(?9\d\d")


@dataclass
class KBPoint:
    doc_id: str
    department_id: str
    doc_title: str
    section: str
    point: str          # «2.2»
    text: str

    @property
    def ref(self) -> str:
        return f"{self.doc_id} п. {self.point}"

    def cite(self) -> str:
        return f"{self.doc_title}, п. {self.point}"


def load_kb(kb_dir: Path = KB) -> list[KBPoint]:
    points = []
    with open(kb_dir / "index.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            title = re.sub(r"\s*\(демо\)", "", r["title"])
            section = ""
            for line in (kb_dir / r["file"]).read_text(encoding="utf-8").splitlines():
                m = re.match(r"^##\s+\d+\.\s+(.+)", line)
                if m:
                    section = m.group(1).strip()
                    continue
                m = re.match(r"^(\d+\.\d+)\.\s+(.+)", line)
                if m:
                    points.append(KBPoint(r["doc_id"], r["department_id"], title, section, m.group(1),
                                          m.group(2).strip()))
    return points


@dataclass
class Answer:
    status: str                      # answer | personal | no_answer | retrieved (без LLM)
    text: str                        # текст для оператора/студента (черновик, никуда не отправляется)
    citations: list = field(default_factory=list)   # ["KB-FIN-01 п. 2.2"]
    checklist: list = field(default_factory=list)   # для personal: что проверить оператору
    points: list = field(default_factory=list)      # найденные пункты [(ref, score)]
    kb_docs: list = field(default_factory=list)     # документы по убыванию (для evaluate.py); [] = «не знаю»
    source: str = "rules"
    error: str = ""

    def to_dict(self):
        return asdict(self)


SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["answer", "personal", "no_answer"]},
        "answer": {"type": "string", "maxLength": 700},
        "citations": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        "checklist": {"type": "array", "items": {"type": "string", "maxLength": 200}, "maxItems": 5},
    },
    "required": ["status", "answer", "citations", "checklist"],
    "additionalProperties": False,
}

SYSTEM = """Ты готовишь черновик ответа оператору университета на вопрос или просьбу студента. Черновик проверит и отправит человек.
Тебе дают вопрос и пункты внутренних положений (база знаний). Отвечай только JSON по схеме.

status:
- answer — пункты прямо отвечают на вопрос. answer: 2–4 предложения на «вы», только факты из пунктов, со ссылками в скобках вида (KB-FIN-01 п. 2.2). citations: использованные пункты в виде «KB-FIN-01 п. 2.2».
- personal — ответ зависит от данных конкретного студента (его долг, его надбавка, его оценка, его оплата). answer: что студенту сделать по пунктам; checklist: 2–4 шага, что оператору проверить в его данных, со сроком из пункта, если он есть.
- no_answer — в пунктах нет ответа именно на этот вопрос (похожая тема — не ответ). answer: «В положениях ответа на этот вопрос нет, передаём специалисту отдела.»; citations и checklist пустые.

Главное правило: отвечай только тем, что пункт говорит ПРЯМО. Если для ответа нужно додумать («раз не разрешено — значит запрещено», «раз не упомянуто — значит нельзя») — это no_answer.

Пример no_answer. Вопрос: «Можно ли хранить велосипед в комнате общежития?» Пункты: о гостях и пропускном режиме. Ответ: {"status": "no_answer", "answer": "В положениях ответа на этот вопрос нет, передаём специалисту отдела.", "citations": [], "checklist": []}

Правила: не придумывай сроки, суммы, телефоны, кабинеты и названия, которых нет в пунктах. Все числа в ответе — только из процитированных пунктов. Не обещай результат. Не повторяй плейсхолдеры вида <ФИО>."""


def build_user(question: str, points: list[KBPoint]) -> str:
    lines = "\n".join(f"[{p.ref}] {p.doc_title} / {p.section}: {p.text}" for p in points)
    return f"Вопрос студента: «{question}»\n\nПункты положений:\n{lines}\n\nОтвет:"


def make_check(points: list[KBPoint]):
    by_ref = {p.ref: p for p in points}

    def norm(c: str) -> str | None:
        m = CITE_RE.search(c)
        return f"{m.group(1)} п. {m.group(2)}" if m else None

    def check(d: dict) -> str | None:
        if d["status"] == "no_answer":
            return None
        if ABSENT_RE.search(d["answer"]):
            return None   # обработает answer(): модель сама сказала, что в пунктах этого нет → «не знаю»
        refs = [norm(c) for c in d["citations"]] + [f"{a} п. {b}" for a, b in CITE_RE.findall(d["answer"])]
        if not refs:
            return "нет ссылок на пункты"
        bad = [r for r in refs if r is None or r not in by_ref]
        if bad:
            return f"ссылка на пункт, которого не выдавали: {bad}"
        allowed = set()
        for r in refs:
            allowed |= {x.replace(",", ".") for x in NUM_RE.findall(by_ref[r].text)}
        body = DOC_RE.sub(" ", CITE_RE.sub(" ", d["answer"] + " " + " ".join(d["checklist"])))
        extra = [x for x in NUM_RE.findall(body) if x.replace(",", ".") not in allowed]
        if extra:
            return f"числа не из цитируемых пунктов: {extra}"
        if PII_RE.search(d["answer"] + " ".join(d["checklist"])):
            return "в ответе ПДн или контакт"
        if d["status"] == "personal" and not d["checklist"]:
            return "personal без чек-листа"
        return None

    return check, norm


class Answerer:
    def __init__(self, embedder, llm=None, points: list[KBPoint] | None = None):
        self.embedder = embedder
        self.llm = llm
        self.points = points if points is not None else load_kb()
        self.P = embedder.encode([f"{p.doc_title}. {p.section}. {p.text}" for p in self.points])

    def search(self, q: np.ndarray, department_id: str | None = None, k: int = TOP_K):
        s = self.P @ q
        if department_id:
            s = s + DEPT_BOOST * np.array([p.department_id == department_id for p in self.points])
        order = np.argsort(-s)[:k]
        return [(self.points[o], float(s[o])) for o in order]

    def reference(self, q: np.ndarray, department_id: str | None = None) -> dict | None:
        """Справочный пункт к жалобе: не ответ, а подсказка оператору («по положению срок выдачи справки…»)."""
        p, s = self.search(q, department_id, k=1)[0]
        if s < KB_REF_THRESHOLD:
            return None
        return {"ref": p.ref, "cite": p.cite(), "text": p.text, "score": round(s, 3)}

    @staticmethod
    def docs_of(found) -> list[str]:
        return list(dict.fromkeys(p.doc_id for p, _ in found))

    def answer(self, question: str, q: np.ndarray, department_id: str | None = None) -> Answer:
        found = self.search(q, department_id)
        pts = [(p.ref, round(s, 3)) for p, s in found]
        docs = self.docs_of(found)
        if self.llm is not None:
            check, norm = make_check([p for p, _ in found])
            r = self.llm.chat_json("answer", PROMPT_VERSION, SYSTEM, build_user(question, [p for p, _ in found]),
                                   SCHEMA, check)
            if r.ok:
                d = r.data
                if d["status"] == "no_answer" or (d["status"] != "no_answer" and ABSENT_RE.search(d["answer"])):
                    why = "" if d["status"] == "no_answer" else "модель ответила, но сама указала, что в пунктах этого нет"
                    return Answer("no_answer", "В положениях ответа на этот вопрос нет, передаём специалисту отдела.",
                                  [], [], pts, [], r.source, why)
                cites = list(dict.fromkeys(filter(None, [norm(c) for c in d["citations"]] +
                                                  [f"{a} п. {b}" for a, b in CITE_RE.findall(d["answer"])])))
                cdocs = list(dict.fromkeys(c.split(" ")[0] for c in cites))
                return Answer(d["status"], d["answer"].strip(), cites, [x.strip() for x in d["checklist"]], pts,
                              cdocs + [x for x in docs if x not in cdocs], r.source)
            err = r.error
        else:
            err = ""
        top = found[0][0]
        text = (f"Ближайший пункт положений: «{top.text}» ({top.cite()}). "
                f"Проверьте, отвечает ли он на вопрос, и уточните детали у специалиста отдела.")
        return Answer("retrieved", text, [top.ref], [], pts, docs, "rules", err)


# ---------------------------------------------------------------- оценка


def _main():
    import argparse

    from unipulse.embed import Embedder, embed_text
    from unipulse.io import load_appeals
    from unipulse.llm import LLM
    from unipulse.pii import mask

    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--llm", type=int, default=0, help="прогнать первые N вопросов через LLM (по одному на документ)")
    a = ap.parse_args()

    df = load_appeals(ROOT / f"data/appeals_{a.split}.csv")
    gold = {r["id"]: r for r in csv.DictReader(open(ROOT / f"data/appeals_{a.split}_gold.csv", encoding="utf-8"))}
    rows = [(i, mask(t)[0]) for i, t in zip(df.id, df.text) if gold[i]["intent"] in ("question", "request")]
    emb = Embedder()
    ans = Answerer(emb)
    Q = emb.encode([embed_text(t) for _, t in rows])
    for boost in (0.0, DEPT_BOOST):
        h1 = h3 = n = 0
        for (i, t), q in zip(rows, Q):
            g = gold[i]
            if not g["kb_doc"]:
                continue
            found = ans.search(q, g["department_id"] if boost else None) if boost else ans.search(q)
            docs = ans.docs_of(found)
            n += 1
            h1 += docs[:1] == [g["kb_doc"]]
            h3 += g["kb_doc"] in docs[:3]
        print(f"поиск (эталонные вопросы, отдел {'из gold' if boost else 'не используется'}): "
              f"hit@1 {h1}/{n}, hit@3 {h3}/{n}")
    if a.llm:
        llm_ans = Answerer(emb, LLM())
        seen, picked = set(), []
        for (i, t), q in zip(rows, Q):   # разнообразие: по одному вопросу на (документ, метка)
            g = gold[i]
            key = (g["kb_doc"], g.get("tricky", ""))
            if key not in seen:
                seen.add(key)
                picked.append((i, t, q))
        picked = picked[:a.llm]
        res = llm_ans.llm.map(lambda x: llm_ans.answer(x[1], x[2], gold[x[0]]["department_id"]), picked)
        for (i, t, _), r in zip(picked, res):
            g = gold[i]
            want = g["kb_doc"] or "нет ответа"
            got = ",".join(r.kb_docs[:1]) or "не знаю"
            print(f"\n{i} [{r.source}] {g.get('tricky', '')}  хотим {want} → {r.status} {got}"
                  f"{'  ошибка: ' + r.error if r.error else ''}\n  В: {t}\n  О: {r.text}"
                  + (f"\n  чек-лист: {r.checklist}" if r.checklist else ""))


if __name__ == "__main__":
    _main()
