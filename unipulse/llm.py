"""LLM-клиент с цепочкой резервов — только свои модели, данные во внешние API не уходят.

Цепочка:  кэш → Qwen3-14B на домашнем ПК (Tailscale, UNIPULSE_LLM_URL) → Qwen3-4B на MacBook (Ollama локально)
          → None (вызывающий код использует шаблон / правила; режим без LLM полностью рабочий).

Два вида серверов (api):
  ollama — POST /api/chat, "think": false, "format": <JSON-схема>; проверка /api/tags.
  openai — llama.cpp llama-server (домашний ПК): POST /v1/chat/completions с ключом (Authorization: Bearer),
           response_format json_schema (сервер ограничивает вывод грамматикой — рассуждать модели некогда, первый
           токен «{»); без схемы — chat_template_kwargs.enable_thinking = false; проверка /health.
Общее: temperature 0, seed 42; <think> вырезается в любом случае.
Ответ: JSON проверяется по схеме (+ своя функция проверки); невалидный → 1 повтор → следующий сервер.
Кэш: out/cache/llm/<задача>/<sha1(model + prompt_version + system + user + schema)>.json.
  При поиске в кэше перебираются модели по порядку цепочки: ответ 14B из кэша используется,
  даже если домашний ПК сейчас недоступен (демо идёт из кэша).
Лог: out/logs/llm.jsonl — время, сервер, задержка, валидность JSON, ошибка.

Переменные окружения:
  UNIPULSE_LLM_URL          https://<имя>.ts.net  или  http://<tailscale-ip>:11434   (домашний ПК; не задано → пропускаем)
  UNIPULSE_LLM_API          openai | ollama   (по умолчанию: ollama, если в адресе порт 11434, иначе openai)
  UNIPULSE_LLM_KEY          ключ llama-server (--api-key); в лог и кэш не пишется
  UNIPULSE_LLM_MODEL        qwen3:14b   (для llama-server — логическое имя: оно входит в ключ кэша)
  UNIPULSE_LLM_TIMEOUT      30          (с на запрос)
  UNIPULSE_LLM_WORKERS      4           (потоков в map; у llama-server 3 слота — лишний подождёт в очереди)
  UNIPULSE_LLM_LOCAL_URL    http://localhost:11434        ("" → отключить локальный резерв)
  UNIPULSE_LLM_LOCAL_MODEL  qwen3:4b
  UNIPULSE_LLM_OFFLINE=1    только кэш, без сетевых запросов (демо без сети)

Проверка: .venv/bin/python -m unipulse.llm            (статус серверов + smoke-тест)
          .venv/bin/python -m unipulse.llm --mock     (проверка логики на имитации сервера)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "out" / "cache" / "llm"
LOG_PATH = ROOT / "out" / "logs" / "llm.jsonl"

TIMEOUT = float(os.environ.get("UNIPULSE_LLM_TIMEOUT", "30"))   # с, на один запрос
WORKERS = int(os.environ.get("UNIPULSE_LLM_WORKERS", "4"))
RETRIES = 1             # повторов на сервер при ошибке/невалидном JSON
HEALTH_TIMEOUT = 3.0    # с, проверка /api/tags или /health (через Tailscale бывает ~1 с)
DOWN_FOR = 60.0         # с, сколько не трогать упавший сервер
# Модели, ответы которых ищем в кэше всегда (сильнее — раньше), даже если их сервера сейчас нет в цепочке
CACHE_MODELS = ["qwen3:14b", "qwen3:4b"]


@dataclass
class Backend:
    name: str
    url: str
    model: str
    api: str = "ollama"           # ollama | openai
    key: str = field(default="", repr=False)   # ключ не печатается в repr/логах
    down_until: float = 0.0

    @property
    def available_now(self) -> bool:
        return time.time() >= self.down_until


@dataclass
class LLMResult:
    data: dict | None             # разобранный и проверенный JSON или None (→ фолбэк у вызывающего)
    source: str                   # cache:<model> | <backend> | fallback
    model: str = ""
    latency: float = 0.0
    error: str = ""
    attempts: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.data is not None


def default_backends() -> list[Backend]:
    out = []
    home = os.environ.get("UNIPULSE_LLM_URL", "").strip()
    if home:
        api = os.environ.get("UNIPULSE_LLM_API", "").strip() or ("ollama" if ":11434" in home else "openai")
        out.append(Backend("home", home.rstrip("/"), os.environ.get("UNIPULSE_LLM_MODEL", "qwen3:14b"),
                           api=api, key=os.environ.get("UNIPULSE_LLM_KEY", "").strip()))
    local = os.environ.get("UNIPULSE_LLM_LOCAL_URL", "http://localhost:11434").strip()
    if local:
        out.append(Backend("local", local.rstrip("/"), os.environ.get("UNIPULSE_LLM_LOCAL_MODEL", "qwen3:4b")))
    return out


def _strip_think(s: str) -> str:
    s = re.sub(r"(?s)<think>.*?</think>", "", s).strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", s, re.S)
    return m.group(1).strip() if m else s


class LLM:
    def __init__(self, backends: list[Backend] | None = None, cache_dir: Path = CACHE_DIR,
                 log_path: Path | None = LOG_PATH, timeout: float = TIMEOUT, retries: int = RETRIES,
                 offline: bool | None = None):
        self.backends = backends if backends is not None else default_backends()
        self.cache_dir = Path(cache_dir)
        self.log_path = Path(log_path) if log_path else None
        self.timeout, self.retries = timeout, retries
        self.offline = (os.environ.get("UNIPULSE_LLM_OFFLINE") == "1") if offline is None else offline
        self._lock = threading.Lock()
        self._health: dict[str, tuple[float, bool]] = {}
        self.stats = {"cache": 0, "ok": 0, "fallback": 0, "invalid": 0, "errors": 0}

    # ---------------------------------------------------------------- служебное

    def _key(self, model, prompt_version, system, user, schema) -> str:
        blob = json.dumps([model, prompt_version, system, user, schema], ensure_ascii=False, sort_keys=True)
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()

    def _cache_path(self, task, key) -> Path:
        return self.cache_dir / task / f"{key}.json"

    def _log(self, rec: dict):
        if not self.log_path:
            return
        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def healthy(self, b: Backend) -> bool:
        """Быстрая проверка /api/tags (2 с), результат помним 60 с: на демо не ждём 30 с мёртвый сервер."""
        if self.offline or not b.available_now:
            return False
        now = time.time()
        cached = self._health.get(b.url)
        if cached and now - cached[0] < DOWN_FOR:
            return cached[1]
        try:
            if b.api == "openai":
                # /health у llama-server без ключа; ключ проверится первым запросом (401 → сервер выключаем)
                r = requests.get(f"{b.url}/health", timeout=HEALTH_TIMEOUT)
                ok = r.ok and r.json().get("status") == "ok"
                self._health[b.url] = (now, ok)
                return ok
            r = requests.get(f"{b.url}/api/tags", timeout=HEALTH_TIMEOUT)
            ok = r.ok
            if ok:
                names = {m.get("name", "") for m in r.json().get("models", [])}
                if names and b.model not in names and f"{b.model}:latest" not in names:
                    ok = False
                    self._log({"t": now, "event": "model_missing", "backend": b.name, "model": b.model,
                               "available": sorted(names)[:10]})
        except Exception:
            ok = False
        self._health[b.url] = (now, ok)
        return ok

    def status(self) -> list[dict]:
        return [{"backend": b.name, "url": b.url, "model": b.model, "api": b.api, "key": bool(b.key),
                 "up": self.healthy(b)} for b in self.backends]

    @staticmethod
    def _validate(data, schema, check):
        if schema:
            import jsonschema
            jsonschema.validate(data, schema)
        if check:
            err = check(data)
            if err:
                raise ValueError(err)

    # ---------------------------------------------------------------- основной вызов

    def chat_json(self, task: str, prompt_version: str, system: str, user: str, schema: dict,
                  check=None, options: dict | None = None) -> LLMResult:
        """Вернёт проверенный JSON или LLMResult(data=None, source='fallback').
        check(data) → None | 'текст ошибки' — своя проверка (ID существуют, цитаты дословны…)."""
        # 1. Кэш: по моделям от сильной к слабой. Если до кэша слабой модели есть ЖИВОЙ сервер более сильной —
        #    спрашиваем его: иначе старый кэш 4B навсегда заслонил бы 14B (найдено 11.12 на первом прогоне 14B).
        models = list(dict.fromkeys([b.model for b in self.backends] + CACHE_MODELS))
        models.sort(key=lambda m: CACHE_MODELS.index(m) if m in CACHE_MODELS else -1)
        for model in models:
            if any(b.model == model and self.healthy(b) for b in self.backends) and not \
                    self._cache_path(task, self._key(model, prompt_version, system, user, schema)).exists():
                break
            p = self._cache_path(task, self._key(model, prompt_version, system, user, schema))
            if p.exists():
                try:
                    rec = json.loads(p.read_text(encoding="utf-8"))
                    self._validate(rec["data"], schema, check)
                    self.stats["cache"] += 1
                    return LLMResult(rec["data"], f"cache:{model}", model, 0.0)
                except Exception:
                    pass  # битый или устаревший кэш — идём к серверу
        # 2. Серверы по цепочке
        attempts = []
        for b in self.backends:
            if not self.healthy(b):
                attempts.append(f"{b.name}: недоступен")
                continue
            for attempt in range(1 + self.retries):
                t0 = time.time()
                rec = {"t": t0, "task": task, "backend": b.name, "model": b.model, "attempt": attempt}
                try:
                    r = self._post(b, system, user, schema, options)
                    lat = time.time() - t0
                    if r.status_code in (401, 403):
                        b.down_until = time.time() + 10 * DOWN_FOR   # неверный ключ: повторять бессмысленно
                        self._health[b.url] = (time.time(), False)
                        rec.update(latency=round(lat, 2), valid_json=False, error=f"HTTP {r.status_code}: ключ")
                        self._log(rec)
                        self.stats["errors"] += 1
                        attempts.append(f"{b.name}: HTTP {r.status_code} — неверный или пустой ключ (UNIPULSE_LLM_KEY)")
                        break
                    r.raise_for_status()
                    content = self._content(b, r.json())
                    rec.update(latency=round(lat, 2), had_think="<think>" in content)
                    try:
                        data = json.loads(_strip_think(content))
                        self._validate(data, schema, check)
                    except Exception as e:
                        self.stats["invalid"] += 1
                        rec.update(valid_json=False, error=str(e)[:200])
                        self._log(rec)
                        attempts.append(f"{b.name}#{attempt}: невалидный ответ ({str(e)[:80]})")
                        continue
                    rec.update(valid_json=True)
                    self._log(rec)
                    key = self._key(b.model, prompt_version, system, user, schema)
                    p = self._cache_path(task, key)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(json.dumps({"model": b.model, "prompt_version": prompt_version, "data": data,
                                             "latency": round(lat, 2)}, ensure_ascii=False), encoding="utf-8")
                    self.stats["ok"] += 1
                    return LLMResult(data, b.name, b.model, lat, attempts=attempts)
                except Exception as e:
                    self.stats["errors"] += 1
                    rec.update(latency=round(time.time() - t0, 2), valid_json=False, error=str(e)[:200])
                    self._log(rec)
                    attempts.append(f"{b.name}#{attempt}: {type(e).__name__}")
                    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
                        b.down_until = time.time() + DOWN_FOR
                        self._health[b.url] = (time.time(), False)
                        break
        self.stats["fallback"] += 1
        return LLMResult(None, "fallback", error="; ".join(attempts) or "нет серверов", attempts=attempts)

    def _post(self, b: Backend, system: str, user: str, schema: dict, options: dict | None):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if b.api == "openai":
            body = {"model": b.model, "stream": False, "messages": messages, "temperature": 0, "seed": 42}
            if schema:
                # Грамматика по схеме сама не даёт начать с <think>: первый токен — «{». enable_thinking=false
                # здесь НЕЛЬЗЯ: шаблон Qwen3 подставляет пустой <think></think> в начало ответа, грамматика его
                # отвергает → HTTP 400 «empty grammar stack» (llama.cpp b11320, проверено 11.12).
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": "answer", "schema": schema, "strict": True}}
            else:
                body["chat_template_kwargs"] = {"enable_thinking": False}
            o = dict(options or {})
            if "num_predict" in o:
                body["max_tokens"] = o.pop("num_predict")
            body.update(o)
            headers = {"Authorization": f"Bearer {b.key}"} if b.key else {}
            return requests.post(f"{b.url}/v1/chat/completions", timeout=self.timeout, json=body, headers=headers)
        return requests.post(f"{b.url}/api/chat", timeout=self.timeout, json={
            "model": b.model, "stream": False, "think": False, "format": schema, "messages": messages,
            "options": {"temperature": 0, "seed": 42, **(options or {})},
        })

    @staticmethod
    def _content(b: Backend, js: dict) -> str:
        if b.api == "openai":
            return ((js.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        return js.get("message", {}).get("content", "")

    def map(self, fn, items, workers: int | None = None):
        """Параллельно (Ollama: OLLAMA_NUM_PARALLEL=4; llama-server: 3 слота), порядок результатов сохраняется."""
        workers = workers or WORKERS
        with ThreadPoolExecutor(max_workers=workers) as ex:
            return list(ex.map(fn, items))


# ---------------------------------------------------------------- самопроверка

SMOKE_SCHEMA = {
    "type": "object",
    "properties": {"intent": {"type": "string", "enum": ["complaint", "question", "request", "unknown"]},
                   "object": {"type": "string"}, "symptom": {"type": "string"}},
    "required": ["intent", "object", "symptom"],
}
SMOKE_SYSTEM = "Ты разбираешь обращения студентов. Отвечай только JSON по схеме."


def _smoke(llm: LLM):
    print("серверы:")
    for s in llm.status():
        key = (", ключ задан" if s["key"] else ", КЛЮЧА НЕТ (UNIPULSE_LLM_KEY)") if s["api"] == "openai" else ""
        print(f"  {s['backend']:6s} {s['url']:40s} {s['api']:6s} {s['model']:12s} "
              f"{'доступен' if s['up'] else 'НЕДОСТУПЕН'}{key}")
    if not llm.backends:
        print("  (нет ни одного: задайте UNIPULSE_LLM_URL или запустите Ollama локально)")
    r = llm.chat_json("smoke", "v1", SMOKE_SYSTEM, "Обращение: «Нет Wi-Fi в ауд. 305, на паре не смогли зайти в UComplex»",
                      SMOKE_SCHEMA)
    print(f"результат: {r.source} за {r.latency:.1f} с → {r.data if r.ok else 'фолбэк: ' + r.error}")
    return r


def _mock_check():
    """Имитация Ollama: проверяем валидный ответ, <think>, невалидный JSON → повтор → резерв, мёртвый сервер, кэш."""
    import tempfile
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    def make_server(behaviour, api="ollama", key=""):
        calls = {"chat": 0, "bodies": []}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if api == "openai":
                    return self._send({"status": "ok"} if self.path == "/health" else {"error": "no"},
                                      200 if self.path == "/health" else 404)
                self._send({"models": [{"name": "qwen3:14b"}, {"name": "qwen3:4b"}]})

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if api == "openai":
                    if self.path != "/v1/chat/completions":
                        return self._send({"error": "path"}, 404)
                    if key and self.headers.get("Authorization") != f"Bearer {key}":
                        return self._send({"error": "Invalid API Key"}, 401)
                    calls["chat"] += 1
                    calls["bodies"].append(req)
                    return self._send({"choices": [{"message": {"role": "assistant",
                                                                "content": behaviour(calls["chat"])}}]})
                calls["chat"] += 1
                assert req["think"] is False and isinstance(req["format"], dict)
                self._send({"message": {"content": behaviour(calls["chat"])}})

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, f"http://127.0.0.1:{srv.server_port}", calls

    good = json.dumps({"intent": "complaint", "object": "Wi-Fi", "symptom": "нет подключения"}, ensure_ascii=False)
    tmp = Path(tempfile.mkdtemp())
    checks = []

    def case(name, cond):
        checks.append(cond)
        print(f"  {'✓' if cond else '✗'} {name}")

    # 1. валидный ответ с <think>, затем кэш
    s1, u1, c1 = make_server(lambda k: "<think>хм</think>" + good)
    llm = LLM([Backend("home", u1, "qwen3:14b")], cache_dir=tmp / "c1", log_path=tmp / "log.jsonl")
    r = llm.chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    case("валидный JSON, <think> вырезан", r.ok and r.source == "home" and r.data["object"] == "Wi-Fi")
    r = llm.chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    case("повторный запрос — из кэша, сервер не дёргали", r.source == "cache:qwen3:14b" and c1["chat"] == 1)
    r = llm.chat_json("t", "v2", "s", "u", SMOKE_SCHEMA)
    case("новая prompt_version — новый запрос", r.source == "home" and c1["chat"] == 2)
    # 2. невалидный → повтор → валидный
    s2, u2, c2 = make_server(lambda k: "не json" if k == 1 else good)
    llm = LLM([Backend("home", u2, "qwen3:14b")], cache_dir=tmp / "c2", log_path=tmp / "log.jsonl")
    r = llm.chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    case("невалидный JSON → 1 повтор → успех", r.ok and c2["chat"] == 2)
    # 3. нарушение схемы на основном → резерв
    s3, u3, c3 = make_server(lambda k: json.dumps({"intent": "жалоба", "object": "x", "symptom": "y"}))
    s4, u4, c4 = make_server(lambda k: good)
    llm = LLM([Backend("home", u3, "qwen3:14b"), Backend("local", u4, "qwen3:4b")],
              cache_dir=tmp / "c3", log_path=tmp / "log.jsonl")
    r = llm.chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    case("ответ вне enum на 14B (2 попытки) → резерв 4B", r.ok and r.source == "local" and c3["chat"] == 2)
    # 4. своя проверка (check) отклоняет → фолбэк
    r = LLM([Backend("local", u4, "qwen3:4b")], cache_dir=tmp / "c4", log_path=None).chat_json(
        "t", "v1", "s", "u", SMOKE_SCHEMA, check=lambda d: "объект не из текста")
    case("check() отклонил оба ответа → фолбэк", not r.ok and r.source == "fallback")
    # 5. мёртвый сервер → быстрый пропуск
    dead = Backend("home", "http://127.0.0.1:9", "qwen3:14b")
    llm = LLM([dead, Backend("local", u4, "qwen3:4b")], cache_dir=tmp / "c5", log_path=None)
    t0 = time.time()
    r = llm.chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    case(f"мёртвый домашний ПК → резерв за {time.time() - t0:.1f} с", r.ok and r.source == "local" and time.time() - t0 < 5)
    # 6. никого нет → фолбэк; офлайн → только кэш
    r = LLM([dead], cache_dir=tmp / "c6", log_path=None).chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    case("нет ни одного сервера → фолбэк без исключения", not r.ok and r.source == "fallback")
    r = LLM([Backend("home", u1, "qwen3:14b")], cache_dir=tmp / "c1", log_path=None, offline=True).chat_json(
        "t", "v1", "s", "u", SMOKE_SCHEMA)
    case("офлайн-режим отдаёт кэш", r.ok and r.source.startswith("cache"))
    r = LLM([Backend("local", u4, "qwen3:4b")], cache_dir=tmp / "c1", log_path=None, offline=True).chat_json(
        "t", "v1", "s", "u", SMOKE_SCHEMA)
    case("кэш 14B найден, даже если домашнего ПК нет в цепочке (демо)", r.ok and r.source == "cache:qwen3:14b")
    # 7. параллельность
    llm = LLM([Backend("local", u4, "qwen3:4b")], cache_dir=tmp / "c7", log_path=None)
    res = llm.map(lambda i: llm.chat_json("t", "v1", "s", f"u{i}", SMOKE_SCHEMA), range(12))
    case("12 запросов в 4 потока, порядок сохранён", all(x.ok for x in res) and c4["chat"] >= 12)
    # 7б. кэш 4B не заслоняет живой 14B; без 14B — берётся
    s6, u6, c6 = make_server(lambda k: good)
    llm = LLM([Backend("home", u6, "qwen3:14b"), Backend("local", u4, "qwen3:4b")], cache_dir=tmp / "c7",
              log_path=None)
    r = llm.chat_json("t", "v1", "s", "u0", SMOKE_SCHEMA)      # u0 уже в кэше c7 от 4B
    case("кэш 4B не заслоняет живой 14B", r.source == "home" and c6["chat"] == 1)
    s6.shutdown()
    r = LLM([dead, Backend("local", u4, "qwen3:4b")], cache_dir=tmp / "c7", log_path=None).chat_json(
        "t", "v1", "s", "u1", SMOKE_SCHEMA)
    case("14B недоступна → кэш 4B", r.source == "cache:qwen3:4b")
    # 8. llama-server (OpenAI-совместимый API с ключом)
    s5, u5, c5 = make_server(lambda k: "<think></think>" + good, api="openai", key="secret-123")
    llm = LLM([Backend("home", u5, "qwen3:14b", api="openai", key="secret-123")], cache_dir=tmp / "c8",
              log_path=tmp / "log.jsonl")
    r = llm.chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    b0 = c5["bodies"][0] if c5["bodies"] else {}
    case("llama-server: /v1/chat/completions с ключом, JSON разобран", r.ok and r.source == "home")
    case("llama-server: схема в response_format, без enable_thinking (иначе HTTP 400 на грамматике)",
         "chat_template_kwargs" not in b0
         and b0.get("response_format", {}).get("json_schema", {}).get("schema") == SMOKE_SCHEMA)
    r = LLM([Backend("home", u5, "qwen3:14b", api="openai")], cache_dir=tmp / "c1", log_path=None,
            offline=True).chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    case("кэш общий: ответ llama-server и Ollama под одним именем модели", r.ok and r.source == "cache:qwen3:14b")
    llm = LLM([Backend("home", u5, "qwen3:14b", api="openai", key="wrong-key"), Backend("local", u4, "qwen3:4b")],
              cache_dir=tmp / "c9", log_path=tmp / "log.jsonl")
    t0 = time.time()
    r = llm.chat_json("t", "v1", "s", "u", SMOKE_SCHEMA)
    r2 = llm.chat_json("t", "v1", "s", "u2", SMOKE_SCHEMA)
    case(f"неверный ключ → сразу резерв 4B, ПК больше не дёргаем ({time.time() - t0:.1f} с)",
         r.ok and r.source == "local" and r2.source == "local" and "ключ" in " ".join(r.attempts)
         and c5["chat"] == 1)
    log_text = open(tmp / "log.jsonl", encoding="utf-8").read()
    case("ключ не попадает в лог", "secret-123" not in log_text and "wrong-key" not in log_text
         and "secret-123" not in repr(llm.backends))
    s5.shutdown()
    logs = [json.loads(x) for x in open(tmp / "log.jsonl", encoding="utf-8")]
    case(f"лог пишется ({len(logs)} записей, есть задержка и valid_json)",
         all("latency" in x and "valid_json" in x for x in logs if "event" not in x))
    for s in (s1, s2, s3, s4):
        s.shutdown()
    print(f"итого {sum(checks)}/{len(checks)}")
    return all(checks)


if __name__ == "__main__":
    import sys
    if "--mock" in sys.argv:
        raise SystemExit(0 if _mock_check() else 1)
    _smoke(LLM())
