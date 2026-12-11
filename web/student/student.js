/* Новое обращение (демо T17): POST /api/appeal → показываем шаги, которые сделала система.
   Облик — student.css + ../shared/ui.css */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const text = $("#text"), send = $("#send"), err = $("#err"), out = $("#result");
  const EMPTY = out.innerHTML;
  let serverOk = false;

  const count = () => ($("#count").textContent = `${text.value.length} / 2000`);
  text.addEventListener("input", count);
  document.querySelectorAll("[data-ex]").forEach((b) => (b.onclick = () => { text.value = b.dataset.ex; $("#building").value = ""; $("#room").value = ""; count(); text.focus(); }));
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); $("#f").requestSubmit(); } });

  async function health() {
    const st = $("#status");
    try {
      const h = await (await fetch("/api/health", { cache: "no-store" })).json();
      serverOk = true;
      st.className = "status on";
      st.innerHTML = `<div class="h"><span class="dot"></span>Разбор работает</div><span class="t">${h.n_appeals} обращений в базе${h.added ? `, из них демо: ${h.added}` : ""}.</span>`;
      $("#srv").textContent = `Сервер на связи · ${h.n_appeals} обращений в базе${h.added ? `, из них демо: ${h.added}` : ""}`;
    } catch (e) {
      serverOk = false;
      st.className = "status";
      st.innerHTML = `<div class="h"><span class="dot"></span>Сервер не запущен</div><span class="t">Отправка не сработает.</span>`;
      $("#srv").innerHTML = `Сервер не запущен — отправка не сработает. Запуск: <code>.venv/bin/python -m unipulse.server</code>`;
    }
  }

  const CLS = { "Связь": "link", "Повтор после починки": "repeat", "Почему НЕ объединили": "not", "Черновик ответа": "draft" };
  function show(j) {
    const a = j.appeal || {};
    const all = j.steps || [];
    const steps = all.filter((s) => s.step !== "Время");
    const t = all.find((s) => s.step === "Время");
    const dept = all.find((s) => s.step === "Маршрут");
    out.className = "card result";
    out.innerHTML = `
      <div class="ok"><span class="tick" aria-hidden="true">✓</span><div><h2>Обращение <span class="id">${esc(a.id)}</span> принято</h2>
        <p>Направлено: ${esc(dept ? dept.text.replace(/\s*\(уверенность.*$/, "") : "в отдел")}. Ответ придёт после проверки сотрудником.</p></div></div>
      <div class="steps-h"><h3>Как система обработала обращение</h3><span class="t">${esc(t ? t.text : "")}</span></div>
      <ol class="steps">${steps.map((s) => `<li class="${CLS[s.step] || ""}">
        <span class="k">${esc(s.step)}</span><span class="v">${esc(s.text)}</span>
        ${s.detail ? `<span class="d ${s.step === "Маскирование" ? "masked" : ""}">${esc(s.detail)}</span>` : ""}</li>`).join("")}</ol>
      <div class="follow"><a href="../operator/#${encodeURIComponent(a.id || a.gid || "")}">Открыть у оператора</a><a class="line" href="../pulse/">Обзор руководства</a></div>`;
  }

  $("#f").addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    const body = { text: text.value.trim(), building: $("#building").value.trim(), room: $("#room").value.trim() };
    if (!body.text) { err.textContent = "Напишите, что случилось."; text.focus(); return; }
    send.disabled = true; send.innerHTML = '<span class="spin" aria-hidden="true"></span>Отправляю…';
    try {
      const r = await fetch("/api/appeal", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || `ошибка ${r.status}`);
      show(j); text.value = ""; count(); health();
    } catch (x) {
      err.textContent = serverOk ? `Не отправилось: ${x.message}. Попробуйте ещё раз.` : "Сервер не запущен — обращение не отправлено.";
    } finally {
      send.disabled = false; send.textContent = "Отправить";
    }
  });

  $("#reset").onclick = async () => {
    try {
      await fetch("/api/reset", { method: "POST" }); await health();
      out.className = "card result empty"; out.innerHTML = EMPTY.replace("Здесь появится результат", "Демо-обращения убраны");
    } catch (e) { err.textContent = "Сервер не запущен."; }
  };

  health(); count();
})();
