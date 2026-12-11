"""Локальный сервер UniPulse: интерфейс web/ + JSON API поверх пайплайна. Только 127.0.0.1, без внешних запросов.

    .venv/bin/python -m unipulse.server [--input data/appeals_dev.csv] [--port 8765] [--llm]

  без --llm  — режим без LLM (шаблоны, правила) — всегда работает;
  --llm      — стадия llm: датасет — только из кэша out/cache/llm (демо из кэша, его готовит T19); живое обращение
               ждёт модель ≤ 20 с, иначе правила.

API (все ответы — JSON, только маскированный текст; формат данных — unipulse/ui_data.py):
  GET  /api/health                 статус: датасет, число обращений, стадия, время прогона
  GET  /api/data                   данные для экранов {meta, departments, groups, problems, appeals, common_causes}
  POST /api/appeal                 {text, building?, room?, date?} → новое обращение прогоняется вместе с датасетом:
                                   {appeal, group, problem, data_version}; дата по умолчанию — последняя в датасете + 1 ч
                                   (иначе «сегодня» далеко от демо-данных и штраф за время мешает привязке)
  POST /api/reset                  убрать добавленные через /api/appeal обращения
  POST /api/upload?name=файл.csv   тело — байты CSV/XLSX → новый текущий датасет
  GET  /api/actions                журнал действий операторов
  POST /api/actions                {type, target, ...} → дописать в out/actions/<датасет>.jsonl (с отметкой времени)
  GET  /api/export?format=csv|xlsx|json   предсказания + черновики (+ последнее действие по обращению)
  GET  /<путь>                     статика из web/ (index.html по умолчанию)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd

from .drafts import plural


def _n_appeals(n: int) -> str:
    return f"{n} {plural(n, 'обращение', 'обращения', 'обращений')}"

os.environ.setdefault("HF_HUB_OFFLINE", "1")
ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
OUT = ROOT / "out"
MAX_UPLOAD = 20 * 1024 * 1024
MAX_TEXT = 2000
# T17: живое обращение ждёт модель не дольше; не успела — правила, ответ модели дойдёт в кэш позже.
# 12.12: 12 с по умолчанию (на сцене не больше ~15 с тишины; 4B на MacBook отвечает за 3–9 с), меняется UNIPULSE_LLM_WAIT
LLM_WAIT = float(os.environ.get("UNIPULSE_LLM_WAIT", "12"))


class State:
    def __init__(self, path: Path, use_llm: bool):
        from unipulse.embed import Embedder
        self.lock = threading.Lock()
        self.use_llm = use_llm
        self.embedder = Embedder()
        self.embedder.encode(["прогрев модели"], save=False)   # первая загрузка bge-m3 — при старте, а не на демо
        self.llm = None
        if use_llm:
            from unipulse.llm import LLM
            self.llm = LLM()
        self.version = 0
        self.load(path)

    def load(self, path: Path, df: pd.DataFrame | None = None):
        from unipulse.io import load_appeals
        self.path = Path(path)
        self.base = df if df is not None else load_appeals(self.path)
        self.added = []          # обращения из /api/appeal (для /api/reset)
        self.seq = self.load_seq()   # последний выданный номер NEW-…: не повторяется ни после сброса, ни после перезапуска
        self.steps = {}          # id живого обращения → шаги разбора в момент поступления (экран оператора)
        # с --llm старт только из кэша: незакэшированные обращения на 4B заняли бы десятки минут; кэш готовит T19
        self.recompute(offline_llm=True)

    def warm_llm(self, text: str) -> str:
        """Извлечение LLM для нового текста в фоне с ожиданием ≤ LLM_WAIT; результат попадает в кэш."""
        if not self.use_llm:
            return "без LLM"
        from unipulse.extract import Extractor
        from unipulse.pii import mask
        box = {}
        th = threading.Thread(target=lambda: box.update(r=Extractor(self.llm).extract(mask(text)[0])), daemon=True)
        t0 = time.time()
        th.start()
        th.join(LLM_WAIT)
        if "r" in box:
            return f"LLM ответила за {time.time() - t0:.1f} с ({box['r'].source})"
        return f"LLM не ответила за {LLM_WAIT:.0f} с — по правилам, уточнение подтянется при следующем пересчёте"

    def recompute(self, offline_llm: bool = False):
        from unipulse.pipeline import run
        from unipulse.ui_data import to_ui
        df = self.base if not self.added else pd.concat([self.base, pd.DataFrame(self.added)], ignore_index=True)
        t0 = time.time()
        llm = self.llm
        if self.use_llm and offline_llm:      # всё, что модель уже знает, — из кэша; ждать её здесь не будем
            from unipulse.llm import LLM
            llm = LLM(offline=True)
        self.result = run(df, stage="llm" if self.use_llm else "location", no_llm=not self.use_llm,
                          embedder=self.embedder, llm=llm, log=lambda *a: None)
        self.ui = to_ui(self.result, source=self.path.name)
        for a in self.ui["appeals"]:
            if a["id"] in self.steps:
                a["steps"] = self.steps[a["id"]]
        self.elapsed = round(time.time() - t0, 2)
        self.version += 1

    @property
    def actions_path(self) -> Path:
        return OUT / "actions" / f"{self.path.stem}.jsonl"

    @property
    def seq_path(self) -> Path:
        return OUT / "actions" / f"{self.path.stem}.seq"

    def load_seq(self) -> int:
        """Журнал действий переживает сброс и перезапуск, поэтому номер NEW-… нельзя выдавать повторно: иначе ответ
        на старое тестовое NEW-001 приклеится к новому NEW-001 (оператор увидит его «отвеченным» чужим текстом).
        Берём максимум из счётчика на диске и из номеров, упомянутых в журнале (на случай, если счётчик потерян)."""
        n = 0
        try:
            n = int(self.seq_path.read_text().strip() or 0)
        except (OSError, ValueError):
            pass
        if self.actions_path.exists():
            found = re.findall(r"NEW-(\d+)", self.actions_path.read_text(encoding="utf-8"))
            n = max([n, *map(int, found)])
        return n

    def next_id(self) -> str:
        self.seq += 1
        self.seq_path.parent.mkdir(parents=True, exist_ok=True)
        self.seq_path.write_text(str(self.seq))
        return f"NEW-{self.seq:03d}"


STATE: State | None = None


def new_appeal_row(body: dict, base: pd.DataFrame, n_added: int, appeal_id: str) -> dict:
    text = str(body.get("text") or "").strip()
    if not text:
        raise ValueError("пустой текст обращения")
    if len(text) > MAX_TEXT:
        raise ValueError(f"текст длиннее {MAX_TEXT} символов")
    if body.get("date"):
        ts = pd.to_datetime(body["date"], errors="coerce")
        if pd.isna(ts):
            raise ValueError("не разобрал дату (нужно ГГГГ-ММ-ДД ЧЧ:ММ)")
    else:
        last = base["ts"].max() if "ts" in base and base["ts"].notna().any() else pd.Timestamp(datetime.now())
        ts = last + timedelta(hours=1 + n_added)
    return {"id": appeal_id, "date": ts.strftime("%Y-%m-%d %H:%M"), "text": text,
            "building": str(body.get("building") or "").strip(), "room": str(body.get("room") or "").strip(), "ts": ts,
            "live": True}   # живое: приписывается к готовым проблемам, базу не перестраивает (group.py)


def explain_new(ui: dict, a: dict, g: dict, p: dict | None, before: list, text: str, llm_note: str,
                elapsed: float) -> list[dict]:
    """Шаги «что сделала система» для формы студента (T17): только факты из результата пайплайна."""
    from unipulse.pii import mask
    deps = {d["id"]: d["name"] for d in ui["departments"]}
    found = mask(text)[1]
    kinds = {"name": "ФИО", "phone": "телефон", "email": "email", "gradebook": "зачётка", "group": "группа"}
    steps = [{"step": "Маскирование", "text": (f"скрыто: {', '.join(f'{kinds.get(k, k)} ×{v}' for k, v in found.items())}"
                                               if found else "персональных данных не найдено"),
              "detail": a["text"]}]
    intents = {"complaint": "жалоба", "question": "вопрос", "request": "просьба", "unknown": "не понятно"}
    steps.append({"step": "Понимание", "text": f"{intents.get(a['intent'], a['intent'])}; место: {a['location']['label']}",
                  "detail": llm_note})
    r = a["route"]
    steps.append({"step": "Маршрут", "text": f"{deps.get(r['department_id'], r['department_id'])} "
                                             f"(уверенность {r['confidence']:.0%})",
                  "detail": ", ".join(f"{deps.get(d, d)} {c:.0%}" for d, c in r["alternatives"][:3])})
    if p:
        mine = set(p["appeal_ids"]) - {a["id"]}
        old = max(before, key=lambda b: len(b & mine), default=set())   # та же проблема до пересчёта
        was = len(old & mine) if old & mine else 0
        if was:
            extra = len(mine) - was
            txt = (f"присоединено к известной проблеме «{p['title']}»: было {was}, стало {_n_appeals(p['size'])}"
                   + (f" (ещё {extra} подтянулось при пересчёте)" if extra > 0 else ""))
        else:
            txt = f"новая проблема «{p['title']}»: {_n_appeals(p['size'])}"
        steps.append({"step": "Связь", "text": txt, "detail": "; ".join(g.get("why_merged") or [])})
    else:
        steps.append({"step": "Связь", "text": "одиночное обращение — похожих в том же месте и по сути нет", "detail": ""})
    if g.get("repeat_of"):
        steps.append({"step": "Повтор после починки", "text": g["repeat_of"]["reason"], "detail": ""})
    cc = (p or {}).get("common_cause")
    if cc:
        steps.append({"step": "Возможна общая причина",
                      "text": f"{cc['title'].removeprefix('Возможна общая причина: ')} (уверенность {cc['confidence']}, гипотеза {cc['hypothesis_id']}; "
                              f"карточки не объединены)", "detail": cc["reason"]})
    # «Почему НЕ объединили» — только если в этом месте есть проблема крупнее той, куда попало обращение:
    # объясняем, почему оно не ушло в главную проблему места (ловушка «проектор в 305» ≠ сеть в 305)
    big = {x["problem_id"]: x["size"] for x in ui["problems"]}
    own = p["size"] if p else 1
    trap = next((w for w in g.get("why_not", []) if w["kind"] == "то же место, другая суть"
                 and big.get(w["ref"], 0) > own), None)
    if trap:
        steps.append({"step": "Почему НЕ объединили",
                      "text": f"с «{trap['text'].rstrip('.')}» ({trap['ref']}): {trap['reason']}", "detail": trap["place"]})
    d = a.get("draft") or {}
    steps.append({"step": "Черновик ответа", "text": d.get("text", ""), "detail": d.get("operator_note", "")})
    steps.append({"step": "Время", "text": f"{elapsed:.1f} с на весь пересчёт ({len(ui['appeals'])} обращений)", "detail": ""})
    return steps


def export_rows(state: State) -> list[dict]:
    last_action = {}
    if state.actions_path.exists():
        for line in state.actions_path.read_text(encoding="utf-8").splitlines():
            try:
                a = json.loads(line)
            except json.JSONDecodeError:
                continue
            for t in a.get("appeal_ids") or [a.get("target")]:
                if t:
                    last_action[t] = f"{a.get('type')} {a.get('at', '')}".strip()
    deps = {d["id"]: d["name"] for d in state.ui["departments"]}
    rows = []
    for a in state.ui["appeals"]:
        d = a.get("draft") or {}
        rows.append({"id": a["id"], "дата": a["date"], "текст (маскирован)": a["text"], "тип": a["intent"],
                     "место": a["location"]["label"], "отдел": deps.get(a["route"]["department_id"]),
                     "department_id": a["route"]["department_id"], "уверенность": a["route"]["confidence"],
                     "проблема": a["problem_id"], "инцидент": a["incident_id"], "группа": a["gid"],
                     "черновик ответа": d.get("text", ""), "режим черновика": d.get("mode", ""),
                     "kb_docs": ";".join((a.get("answer") or {}).get("kb_docs", [])),
                     "действие оператора": last_action.get(a["id"], "")})
    return rows


class Handler(SimpleHTTPRequestHandler):
    server_version = "UniPulse"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

    def log_message(self, fmt, *args):   # без лишнего шума; тексты обращений в лог не пишем
        if "/api/" in (self.path or ""):
            print(f"{self.log_date_time_string()} {self.command} {urlparse(self.path).path} → {args[1] if len(args) > 1 else ''}")

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    # --- ответы --------------------------------------------------------------------------------------
    def send_json(self, obj, status=HTTPStatus.OK):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file_bytes(self, data: bytes, ctype: str, filename: str):
        from urllib.parse import quote
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename)}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def error(self, msg, status=HTTPStatus.BAD_REQUEST):
        self.send_json({"error": msg}, status)

    def read_body(self, limit=1024 * 1024) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError(f"слишком большой запрос ({n} байт)")
        return self.rfile.read(n) if n else b""

    def read_json(self) -> dict:
        raw = self.read_body()
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("тело запроса — не JSON")
        if not isinstance(data, dict):
            raise ValueError("ожидался JSON-объект")
        return data

    # --- маршруты ------------------------------------------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        st = STATE
        if u.path == "/api/health":
            return self.send_json({"ok": True, "dataset": st.path.name, "n_appeals": len(st.ui["appeals"]),
                                   "added": len(st.added), "live_ids": [r["id"] for r in st.added], "stage": st.result["meta"]["stage"],
                                   "llm": st.use_llm, "recompute_sec": st.elapsed, "version": st.version})
        if u.path == "/api/data":
            with st.lock:
                return self.send_json({**st.ui, "data_version": st.version})
        if u.path == "/api/actions":
            p = st.actions_path
            items = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []
            return self.send_json({"actions": items})
        if u.path == "/api/export":
            fmt = (parse_qs(u.query).get("format") or ["csv"])[0]
            with st.lock:
                rows = export_rows(st)
            name = f"unipulse_{st.path.stem}"
            if fmt == "json":
                data = json.dumps({"appeals": rows, "problems": st.ui["problems"],
                                   "common_causes": st.ui.get("common_causes", [])}, ensure_ascii=False, indent=1)
                return self.send_file_bytes(data.encode("utf-8"), "application/json", f"{name}.json")
            if fmt in ("csv", "xlsx"):
                import tempfile
                from unipulse.io import export
                with tempfile.TemporaryDirectory() as tmp:
                    path = export(rows, Path(tmp) / f"{name}.{fmt}")
                    data = path.read_bytes()
                ctype = "text/csv; charset=utf-8" if fmt == "csv" else \
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                return self.send_file_bytes(data, ctype, f"{name}.{fmt}")
            return self.error("format: csv | xlsx | json")
        if u.path.startswith("/api/"):
            return self.error("нет такого метода", HTTPStatus.NOT_FOUND)
        return super().do_GET()   # статика web/ (SimpleHTTPRequestHandler не выпускает за пределы directory)

    def do_POST(self):
        u = urlparse(self.path)
        st = STATE
        try:
            if u.path == "/api/appeal":
                body = self.read_json()
                t0 = time.time()
                with st.lock:
                    row = new_appeal_row(body, st.base, len(st.added), "")   # сначала проверка текста и даты
                    row["id"] = st.next_id()
                    before = [set(x["appeal_ids"]) for x in st.ui["problems"]]
                    llm_note = st.warm_llm(row["text"])
                    st.added.append(row)
                    try:
                        st.recompute(offline_llm=True)
                    except Exception:
                        st.added.pop()
                        raise
                    ui = st.ui
                    a = next(x for x in ui["appeals"] if x["id"] == row["id"])
                    g = next(x for x in ui["groups"] if x["gid"] == a["gid"])
                    p = next((x for x in ui["problems"] if x["problem_id"] == a["problem_id"]), None)
                    steps = explain_new(ui, a, g, p, before, row["text"], llm_note, time.time() - t0)
                    st.steps[row["id"]] = a["steps"] = steps
                    return self.send_json({"appeal": a, "group": g, "problem": p, "steps": steps,
                                           "data_version": st.version, "recompute_sec": st.elapsed})
            if u.path == "/api/reset":
                with st.lock:
                    st.added, st.steps = [], {}
                    # действия только по живым обращениям (NEW-…) уходят вместе с ними; копия — в .bak
                    if st.actions_path.exists():
                        lines = st.actions_path.read_text(encoding="utf-8").splitlines()
                        def live_only(ln):
                            try:
                                ids = json.loads(ln).get("appeal_ids") or [json.loads(ln).get("target", "")]
                            except Exception:
                                return False
                            return bool(ids) and all(str(i).startswith("NEW-") for i in ids)
                        gone = [ln for ln in lines if live_only(ln)]
                        if gone:
                            with st.actions_path.with_suffix(".jsonl.bak").open("a", encoding="utf-8") as f:
                                f.write("\n".join(gone) + "\n")
                            keep = [ln for ln in lines if not live_only(ln)]
                            st.actions_path.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
                    st.recompute(offline_llm=True)
                return self.send_json({"ok": True, "data_version": st.version})
            if u.path == "/api/actions":
                body = self.read_json()
                if not body.get("type"):
                    raise ValueError("нужно поле type (approve / reassign / exclude / split / confirm / …)")
                body["at"] = datetime.now().isoformat(timespec="seconds")
                body["dataset"] = st.path.name
                st.actions_path.parent.mkdir(parents=True, exist_ok=True)
                with st.lock, open(st.actions_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(body, ensure_ascii=False) + "\n")
                return self.send_json({"ok": True, "action": body})
            if u.path == "/api/upload":
                from unipulse.io import load_appeals
                name = Path((parse_qs(u.query).get("name") or ["upload.csv"])[0]).name
                if Path(name).suffix.lower() not in (".csv", ".xlsx", ".xls"):
                    raise ValueError("нужен файл .csv или .xlsx (?name=файл.csv)")
                data = self.read_body(MAX_UPLOAD)
                if not data:
                    raise ValueError("пустой файл")
                dst = OUT / "uploads" / f"{datetime.now():%Y%m%d-%H%M%S}_{name}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
                df = load_appeals(dst)
                if df.empty:
                    raise ValueError("в файле нет обращений (нужна колонка с текстом)")
                with st.lock:
                    st.load(dst, df)
                return self.send_json({"ok": True, "dataset": dst.name, "n_appeals": len(df),
                                       "recompute_sec": st.elapsed, "data_version": st.version})
            return self.error("нет такого метода", HTTPStatus.NOT_FOUND)
        except ValueError as e:
            return self.error(str(e))
        except Exception as e:   # не роняем сервер на демо; текст ошибки без данных обращений
            return self.error(f"{type(e).__name__}: {e}", HTTPStatus.INTERNAL_SERVER_ERROR)


def main():
    global STATE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=str(ROOT / "data" / "appeals_dev.csv"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--llm", action="store_true", help="стадия llm (кэш + локальная Ollama)")
    a = ap.parse_args()
    t0 = time.time()
    STATE = State(Path(a.input), a.llm)
    print(f"UniPulse: {STATE.path.name}, {len(STATE.ui['appeals'])} обращений, стадия {STATE.result['meta']['stage']}, "
          f"готов за {time.time() - t0:.1f} с → http://127.0.0.1:{a.port}/", flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
