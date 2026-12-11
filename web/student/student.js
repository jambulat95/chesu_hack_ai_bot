/* Чат студента. Каждое сообщение — обращение (POST /api/appeal). Студент не видит, что делает система:
   только свои сообщения и ответы сотрудника. Ответ = действие оператора reply / approve в /api/actions,
   в котором есть id обращения студента; проверяем раз в 3 с. Переписка хранится в браузере студента. */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const pad = (n) => String(n).padStart(2, "0");
  const hm = (ms) => { const d = new Date(ms); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
  const KEY = "unipulse.student.chat";
  const text = $("#text"), sendBtn = $("#send"), log = $("#log");

  let mine = [];      // {text, at, id?, masked?, state: sending|sent|fail}
  let replies = [];   // {text, at, key}
  const seen = new Set();
  try { mine = JSON.parse(localStorage.getItem(KEY) || "[]"); } catch (_) { mine = []; }
  mine.forEach((m) => { if (m.state === "sending") m.state = "fail"; });
  const save = () => localStorage.setItem(KEY, JSON.stringify(mine));

  async function getJSON(u) { const r = await fetch(u, { cache: "no-store" }); if (!r.ok) throw new Error(r.status); return r.json(); }

  function render() {
    $("#new").hidden = !mine.length;
    if (!mine.length) {
      log.innerHTML = `<div class="hello"><b>Здравствуйте!</b>Опишите проблему или задайте вопрос.<br>Сотрудник университета ответит здесь.
        <div class="sugg">
          <button type="button" data-ex="Опять нет интернета в 305 аудитории третьего корпуса, ничего не грузится">Опять нет интернета в 305</button>
          <button type="button" data-ex="В 305 аудитории третьего корпуса не работает проектор">Не работает проектор</button>
          <button type="button" data-ex="Как оформить академ?">Как оформить академ?</button>
        </div></div>`;
      return;
    }
    const items = mine.map((m, i) => ({ me: true, i, ...m })).concat(replies.map((r) => ({ me: false, ...r })))
      .sort((a, b) => a.at - b.at);
    log.innerHTML = items.map((x) => x.me
      ? `<div class="m me ${x.state === "fail" ? "fail" : ""}"><span class="b">${esc(x.text)}</span>${
          x.state === "fail" ? `<span class="t err">Не отправлено · <button type="button" data-retry="${x.i}">повторить</button></span>`
          : `<span class="t">${hm(x.at)}${x.state === "sending" ? "" : " · ✓"}</span>`}</div>${
        x.state === "sending" ? procHTML() : x.receipt ? receiptHTML(x) : ""}`
      : `<div class="m them ${seen.has(x.key) ? "" : "new"}"><span class="who">Сотрудник университета</span><span class="b">${esc(x.text)}</span><span class="t">${hm(x.at)}</span></div>`
    ).join("");
    replies.forEach((r) => seen.add(r.key));
    log.scrollTop = log.scrollHeight;
  }

  function procHTML() {
    return `<div class="proc" role="status"><span><i></i>Скрываем личные данные</span><span><i></i>Разбираемся, о чём обращение</span><span><i></i>Ищем похожие и нужный отдел</span></div>`;
  }
  function receiptHTML(m) {
    const r = m.receipt, fresh = r.fresh; r.fresh = false;
    return `<div class="rcpt${fresh ? " fresh" : ""}">
      <b><span class="ok">✓</span>Обращение принято<span class="id">${esc(m.id || "")}</span></b>
      ${r.dept ? `<span>Передано: <em>${esc(r.dept)}</em></span>` : ""}
      ${r.nth > 1 ? `<span>Об этой проблеме уже знают — вы ${r.nth}-й, кто о ней сообщил</span>` : ""}
      ${r.hidden ? `<span class="dim">Перед обработкой скрыто: ${esc(r.hidden)}</span>` : ""}
      <span class="dim">Ответит сотрудник — здесь же</span></div>`;
  }

  async function deliver(m) {
    m.state = "sending"; save(); render();
    try {
      const r = await fetch("/api/appeal", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: m.text }) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.status);
      m.id = j.appeal.id; m.masked = j.appeal.text; m.state = "sent";
      /* квитанция студенту: куда передано, знают ли уже о проблеме, что скрыто — только факты из ответа сервера */
      const st = (k) => (j.appeal.steps || []).find((x) => x.step === k)?.text || "";
      const link = st("Связь").match(/было (\d+), стало (\d+)/);
      m.receipt = { dept: st("Маршрут").replace(/ \(уверенность.*$/, "").replace(/ \(.*\)$/, ""),
        nth: link ? +link[2] : 0, hidden: /^скрыто:/.test(st("Маскирование")) ? st("Маскирование").replace(/^скрыто:\s*/, "") : "",
        fresh: true };
    } catch (_) { m.state = "fail"; }
    save(); render();
  }

  function submit() {
    const t = text.value.trim(); if (!t) return;
    const m = { text: t, at: Date.now(), state: "sending" };
    mine.push(m); text.value = ""; grow();
    deliver(m);
  }

  /* ответы сотрудника: reply / approve с id обращений студента, не раньше самого сообщения.
     Номера NEW-… сервер не выдаёт повторно; если наших обращений на сервере больше нет (сброс демо,
     перезапуск), переписка устарела — начинаем заново. */
  async function poll() {
    const sent = mine.filter((m) => m.id);
    if (!sent.length) return;
    try {
      const h = await getJSON("/api/health");
      if (Array.isArray(h.live_ids) && !sent.some((m) => h.live_ids.includes(m.id))) {
        mine = []; replies = []; save(); return render();   // демо сброшено
      }
      const acts = (await getJSON("/api/actions")).actions || [];
      const out = [], keys = new Set();
      acts.forEach((a) => {
        if ((a.type !== "reply" && a.type !== "approve") || !a.text) return;
        const at = new Date(a.at).getTime();
        const hit = sent.some((m) => (a.appeal_ids || []).includes(m.id) && at >= m.at - 5000);
        const key = a.at + "|" + a.text;
        if (hit && !keys.has(key)) { keys.add(key); out.push({ text: a.text, at, key }); }
      });
      if (out.length !== replies.length) { replies = out; render(); }
    } catch (_) {}
  }

  function grow() { text.style.height = "auto"; text.style.height = Math.min(160, text.scrollHeight) + "px"; sendBtn.classList.toggle("on", !!text.value.trim()); }
  text.addEventListener("input", grow);
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } });
  $("#f").addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  log.addEventListener("click", (e) => {
    const ex = e.target.closest("[data-ex]"); if (ex) { text.value = ex.dataset.ex; grow(); text.focus(); return; }
    const rt = e.target.closest("[data-retry]"); if (rt) deliver(mine[+rt.dataset.retry]);
  });
  $("#new").onclick = () => { mine = []; replies = []; seen.clear(); save(); render(); text.focus(); };

  render(); grow(); text.focus();
  poll().then(() => replies.forEach((r) => seen.add(r.key)));
  setInterval(poll, 3000);
})();
