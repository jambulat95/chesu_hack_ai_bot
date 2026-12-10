/* UniPulse — интерфейс оператора и руководства. Без зависимостей и сети: данные из data/demo.js,
   действия людей — в localStorage (и в экспорт). Живой разбор и загрузка CSV — через локальный сервер (/api). */
(() => {
  "use strict";
  const D = window.UNIPULSE_DATA;
  const SHORT = { IT: "ИТ-служба", AHCH: "АХЧ", UMU: "Учебно-метод. управление", DEK: "Деканаты", FIN: "Бухгалтерия",
    DORM: "Общежития", FOOD: "Комбинат питания", LIB: "Библиотека", SEC: "Служба безопасности", UNKNOWN: "Не определено" };
  const DEPT = Object.fromEntries(D.departments.map((d) => [d.id, d]));
  const APPEAL = Object.fromEntries(D.appeals.map((a) => [a.id, a]));
  const PROBLEM = Object.fromEntries(D.problems.map((p) => [p.problem_id, p]));
  const INTENT = { complaint: "жалоба", question: "вопрос", request: "просьба", unknown: "не ясно" };
  const KEY = "unipulse.actions.v1";

  const ICON = {
    plus: '<path d="M8 3v10M3 8h10"/>',
    search: '<circle cx="7" cy="7" r="4.5"/><path d="m10.5 10.5 3 3"/>',
    upload: '<path d="M8 11V3M4.5 6.5 8 3l3.5 3.5M3 13h10"/>',
    download: '<path d="M8 3v8M4.5 7.5 8 11l3.5-3.5M3 13h10"/>',
    check: '<path d="m3.5 8.5 3 3 6-7"/>',
    undo: '<path d="M4 6h6a3 3 0 0 1 0 6H7"/><path d="M6.5 3.5 4 6l2.5 2.5"/>',
    pulse: '<path d="M1 8h3l1.5-4 3 8L10 8h5"/>',
  };
  const icon = (n, size = 16) => `<svg class="i" width="${size}" height="${size}" viewBox="0 0 16 16" aria-hidden="true">${ICON[n]}</svg>`;

  // ---- Состояние ---------------------------------------------------------------------------
  const load = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
  const S = Object.assign({ approved: {}, drafts: {}, excluded: {}, reassigned: {}, reviewed: {}, log: [] }, load());
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch { /* приватный режим */ } };
  const logAct = (type, data) => { S.log.push({ at: new Date().toISOString().slice(0, 16), type, ...data }); save(); };
  const ui = { role: "operator", dept: "IT", filter: "pending", q: "", sel: null, mgmtDept: null, open: {}, showAll: false, intake: false, intakeMsg: "" };

  // ---- Утилиты -----------------------------------------------------------------------------
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const plural = (n, one, few, many) => {
    const a = n % 10, b = n % 100;
    return a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many;
  };
  const nAppeals = (n) => `${n} ${plural(n, "обращение", "обращения", "обращений")}`;
  const forAppeals = (n) => `для ${n} ${plural(n, "обращения", "обращений", "обращений")}`;
  const dt = (s) => (s ? new Date(s.replace(" ", "T")) : null);
  const pad = (x) => String(x).padStart(2, "0");
  const dmy = (d) => `${pad(d.getDate())}.${pad(d.getMonth() + 1)}`;
  const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  function span(a, b) {
    const s = dt(a), e = dt(b || a);
    if (!s) return "дата не указана";
    if (dmy(s) === dmy(e)) return s.getTime() === e.getTime() ? `${dmy(s)}, ${hm(s)}` : `${dmy(s)}, ${hm(s)}–${hm(e)}`;
    return `${dmy(s)}–${dmy(e)}`;
  }
  function dur(a, b) {
    const m = Math.round((dt(b) - dt(a)) / 60000);
    if (!(m > 0)) return "";
    if (m < 60) return `${m} мин`;
    if (m < 60 * 24) return `${Math.floor(m / 60)} ч ${m % 60 ? (m % 60) + " мин" : ""}`.trim();
    const d = Math.round(m / 1440);
    return `${d} ${plural(d, "день", "дня", "дней")}`;
  }
  const firstSentence = (t) => { const s = t.trim().split(/(?<=[.!?])\s+(?=[А-ЯЁA-Z])/)[0].replace(/[.!]+$/, ""); return s.length > 80 ? s.slice(0, 79).replace(/\s\S*$/, "") + "…" : s; };
  let toastTimer;
  function toast(msg) {
    const t = document.getElementById("toast");
    t.textContent = msg; t.classList.add("on");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("on"), 3600);
  }

  // ---- Группы с учётом действий людей ------------------------------------------------------
  function groups() {
    const out = [];
    for (const g0 of D.groups) {
      const ids = g0.appeal_ids.filter((id) => !S.excluded[id]);
      if (!ids.length) continue;
      out.push({ ...g0, ids, department_id: S.reassigned[g0.gid] || g0.department_id, reassignedFrom: S.reassigned[g0.gid] ? g0.department_id : null });
    }
    for (const [id, from] of Object.entries(S.excluded)) {
      const a = APPEAL[id], src = D.groups.find((g) => g.gid === from);
      if (!a || !src) continue;
      const gid = `${id}`;
      const dep = S.reassigned[gid] || src.department_id;
      out.push({
        gid, problem_id: "", department_id: dep, intent: a.intent, title: firstSentence(a.text), ids: [id], appeal_ids: [id],
        places: a.location.building ? [a.location.label] : [], start: a.date, end: a.date, regulation: src.regulation, precedent: null,
        kb: [], why_not: [], possibly_related: [], route_alternatives: a.route.alternatives, route_confidence: a.route.confidence,
        excludedFrom: from, reassignedFrom: S.reassigned[gid] ? src.department_id : null,
        draft: `Здравствуйте! Ваше обращение передано: ${DEPT[dep].name}.` + (src.regulation ? ` По регламенту «${src.regulation.title}»: ${src.regulation.sla.toLowerCase()}.` : "") + " Спасибо, что сообщили.",
      });
    }
    return out;
  }
  const isDone = (g) => !!S.approved[g.gid];
  const score = (g) => (g.repeat_of ? 1e6 : 0) + g.ids.length * 1000 + (dt(g.end)?.getTime() || 0) / 1e10;

  function filtered(all) {
    const q = ui.q.trim().toLowerCase();
    return all.filter((g) => g.department_id === ui.dept)
      .filter((g) => ({ pending: !isDone(g), repeat: !!g.repeat_of, questions: g.intent === "question" || g.intent === "request", done: isDone(g), all: true }[ui.filter]))
      .filter((g) => !q || g.gid.toLowerCase().includes(q) || g.title.toLowerCase().includes(q) || g.ids.some((id) => id.toLowerCase().includes(q) || APPEAL[id].text.toLowerCase().includes(q)))
      .sort((a, b) => (isDone(a) - isDone(b)) || score(b) - score(a));
  }

  // ---- Навигация ---------------------------------------------------------------------------
  function renderNav(all) {
    const pending = {};
    for (const g of all) if (!isDone(g)) pending[g.department_id] = (pending[g.department_id] || 0) + 1;
    const repeatDept = new Set(all.filter((g) => g.repeat_of && !isDone(g)).map((g) => g.department_id));
    const items = D.departments.map((d) => {
      const cur = ui.role === "operator" ? ui.dept === d.id : ui.mgmtDept === d.id;
      const n = pending[d.id] || 0;
      return `<button class="item" data-dept="${d.id}" aria-current="${cur}" title="${esc(d.name)}">${esc(SHORT[d.id])}<span class="cnt num ${repeatDept.has(d.id) && ui.role === "operator" ? "hot" : ""}">${n}</span></button>`;
    }).join("");
    document.getElementById("nav").innerHTML = `
      <div class="brand">${icon("pulse", 22)}<span>UniPulse<small>обращения студентов</small></span></div>
      <div class="roles" role="group" aria-label="Роль">
        <button data-role="operator" aria-pressed="${ui.role === "operator"}">Оператор</button>
        <button data-role="mgmt" aria-pressed="${ui.role === "mgmt"}">Руководство</button>
      </div>
      <h4>${ui.role === "operator" ? "Отдел · ждут ответа" : "Фильтр по отделу"}</h4>
      ${items}
      <h4 style="margin-top:12px">Данные</h4>
      <button class="item" data-act="upload">${icon("upload")}<span style="flex:1">Загрузить CSV</span></button>
      <button class="item" data-act="export">${icon("download")}<span style="flex:1">Экспорт решений</span></button>
      <input type="file" id="file" accept=".csv,.xlsx" hidden>
      <div class="spacer"></div>
      <div class="foot">Данные демонстрационные: ${D.meta.n_appeals} синтетических обращений. Везде только маскированный текст. Ответы никуда не отправляются.</div>`;
  }

  // ---- Оператор ----------------------------------------------------------------------------
  function renderOperator(all) {
    const list = filtered(all);
    const mine = all.filter((g) => g.department_id === ui.dept);
    if (!ui.sel || !all.some((g) => g.gid === ui.sel && g.department_id === ui.dept)) ui.sel = list[0]?.gid || null;
    const cnt = {
      pending: mine.filter((g) => !isDone(g)).length, repeat: mine.filter((g) => g.repeat_of).length,
      questions: mine.filter((g) => g.intent === "question" || g.intent === "request").length, done: mine.filter(isDone).length, all: mine.length,
    };
    const chip = (k, label) => `<button class="chip" data-filter="${k}" aria-pressed="${ui.filter === k}">${label}<span class="n num"> ${cnt[k]}</span></button>`;
    const rows = list.map((g) => {
      const stamps = (g.repeat_of ? '<span class="stamp repeat">повтор</span>' : "") +
        (g.intent === "question" || g.intent === "request" ? `<span class="stamp q">${INTENT[g.intent]}</span>` : "") +
        (isDone(g) ? '<span class="stamp ok">одобрено</span>' : "");
      const where = g.places.length ? g.places.join("; ") : "место не указано";
      return `<button class="row ${isDone(g) ? "done" : ""}" data-gid="${esc(g.gid)}" aria-current="${g.gid === ui.sel}">
        <span class="no num">№ ${esc(g.gid)}</span><b>${esc(g.title)}${stamps}</b>
        <small class="num">${nAppeals(g.ids.length)} · ${esc(where)} · ${span(g.start, g.end)}</small></button>`;
    }).join("");
    const emptyText = { pending: "Все группы отдела разобраны. Одобренные — во вкладке «Одобрено».", repeat: "Повторов после починки в отделе нет.",
      questions: "Вопросов и просьб нет.", done: "Пока ничего не одобрено.", all: "В отделе нет обращений." }[ui.filter];
    const sel = all.find((g) => g.gid === ui.sel);
    document.getElementById("main").innerHTML = `
      <div class="operator">
        <section class="journal" aria-label="Журнал входящих">
          <div class="jhead"><h1>Журнал входящих<small>${esc(DEPT[ui.dept].name)}</small></h1>
            <button class="btn small" data-act="intake" aria-expanded="${ui.intake}">${icon("plus")}Обращение</button></div>
          ${ui.intake ? intakeHtml() : ""}
          <div class="search">${icon("search")}<label class="sr" for="q">Поиск</label><input id="q" type="search" placeholder="ID, номер группы или текст" value="${esc(ui.q)}"></div>
          <div class="chips" role="group" aria-label="Фильтр">${chip("pending", "Ждут ответа")}${chip("repeat", "Повторы")}${chip("questions", "Вопросы")}${chip("done", "Одобрено")}${chip("all", "Все")}</div>
          <div class="rows">${rows || `<div class="empty"><b>Пусто</b>${emptyText}</div>`}</div>
        </section>
        <section class="doc" id="doc" aria-label="Группа обращений">${sel ? docHtml(sel) : '<div class="empty"><b>Выберите группу слева</b>Здесь будут обращения группы, основания объединения и ответ.</div>'}</section>
      </div>`;
  }

  function intakeHtml() {
    return `<div class="intake"><label for="intake-text" style="font-size:13px;font-weight:600">Новое обращение</label>
      <textarea id="intake-text" placeholder="Например: в 305 опять нет интернета, уже чинили"></textarea>
      <div class="row2"><span class="msg ${ui.intakeMsg.startsWith("!") ? "err" : ""}">${esc(ui.intakeMsg.replace(/^!/, ""))}</span>
      <button class="btn small" data-act="intake-cancel">Отмена</button><button class="btn small primary" style="padding:5px 12px;font-size:13px" data-act="intake-send">Разобрать</button></div></div>`;
  }

  function docHtml(g) {
    const apps = g.ids.map((id) => APPEAL[id]);
    const n = apps.length, done = S.approved[g.gid];
    const reg = g.regulation, prec = g.precedent;
    const p = g.problem_id ? PROBLEM[g.problem_id] : null;
    const isQ = g.intent === "question" || g.intent === "request";
    const alt = (g.route_alternatives || []).filter(([, s]) => s >= 0.05).map(([d, s]) => `<b>${esc(SHORT[d])}</b> ${Math.round(s * 100)}%`).join(" · ");
    const meta = [g.problem_id ? `Проблема ${g.problem_id}: ${nAppeals(p.size)}, ${p.n_incidents} ${plural(p.n_incidents, "инцидент", "инцидента", "инцидентов")}` : "Одиночное обращение",
      g.excludedFrom ? `исключено из ${g.excludedFrom}` : "", g.reassignedFrom ? `переназначено из «${SHORT[g.reassignedFrom]}»` : ""].filter(Boolean).join(" · ");

    // Почему вместе
    const why = [];
    if (n > 1) {
      const known = apps.filter((a) => a.location.building && !a.place_not_specified).map((a) => a.id);
      const noPlace = apps.filter((a) => !a.location.building || a.place_not_specified).map((a) => a.id);
      if (g.places.length) why.push([`Одно место: ${g.places.join("; ")}`, known]);
      if (noPlace.length) why.push([`Без места: ${noPlace.join(", ")} — привязаны по смыслу и времени, без явного соперника`, noPlace]);
      if (g.min_similarity != null) why.push([`Тексты близки по смыслу: сходство не ниже ${g.min_similarity.toFixed(2)}`, g.ids]);
      if (g.start !== g.end) why.push([`Окно времени: ${span(g.start, g.end)}${dur(g.start, g.end) ? ` (${dur(g.start, g.end)})` : ""}`, g.ids]);
    } else {
      why.push([g.excludedFrom ? `Оператор исключил из группы ${g.excludedFrom}` : "Похожих обращений в том же месте и в то же время нет", g.ids]);
    }
    for (const r of g.possibly_related || []) {
      const label = r.startsWith("single:") ? r.slice(7) : r;
      why.push([`Возможно связано с ${label} — не объединено: нет явного отрыва от других кандидатов`, []]);
    }
    const whyNot = (g.why_not || []).map((w) => `<li><span class="ref">${esc(w.ref)}</span> · ${esc(w.place)} · «${esc(firstSentence(w.text))}» <span class="sim num">сходство ${w.similarity.toFixed(2)}</span>, но ${esc(w.reason)}</li>`).join("");

    const rows = apps.map((a) => `<tr data-id="${a.id}">
      <td class="id">${a.id}</td><td class="t num">${span(a.date)}</td>
      <td>${esc(a.text)}${(g.repeat_of && /снова|опять|уже чинили|второй раз|как и|не решена/i.test(a.text)) ? '<span class="mark">повтор</span>' : ""}</td>
      <td class="place">${esc(a.location.label)}</td>
      <td class="act">${n > 1 && !done ? `<button class="link quiet" data-exclude="${a.id}" title="Это обращение не о том же — вынести в отдельную группу">Исключить</button>` : ""}</td></tr>`).join("");

    const sources = [];
    if (isQ) {
      (g.kb || []).forEach((k, i) => sources.push(`<details class="src" ${i === 0 ? "open" : ""}><summary><b>п. ${esc(k.num)}</b>${esc(k.title)}<span class="s num">${i === 0 ? "в ответе" : "похожий пункт"}</span></summary>
        <div class="body"><div class="k">${esc(k.doc)} · ${esc(k.section)}</div>${esc(k.text)}</div></details>`));
      if (!g.kb?.length) sources.push('<div class="src none">Подходящих пунктов в базе знаний нет</div>');
    } else {
      if (reg) sources.push(`<details class="src"><summary><b>${esc(reg.id)}</b>${esc(reg.title)}<span class="s">${esc(reg.sla)}</span></summary><div class="body">${esc(reg.text)}</div></details>`);
      if (prec) sources.push(`<details class="src"><summary><b>${esc(prec.id)}</b>Прецедент: ${esc(prec.title)}<span class="s num">${esc(prec.days)} дн.</span></summary>
        <div class="body"><div class="k">${esc(prec.location || "место не указано")} · закрыт ${esc(prec.closed)}</div>${esc(prec.resolution)}</div></details>`);
      else sources.push('<div class="src none">Похожих прецедентов не найдено</div>');
    }
    const draft = S.drafts[g.gid] ?? g.draft;
    const edited = S.drafts[g.gid] != null && S.drafts[g.gid] !== g.draft;
    const deptOptions = D.departments.filter((d) => d.id !== g.department_id).map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("");

    return `
      <article class="sheet">
        <div class="shead">
          <div>
            <h2>${esc(g.title)}</h2>
            <div class="facts num"><span>Вх. № <b>${esc(g.gid)}</b></span><span><b>${nAppeals(n)}</b></span><span>${span(g.start, g.end)}</span><span>${esc(g.places.join("; ") || "место не указано")}</span><span>тип: ${INTENT[g.intent]}</span></div>
            ${g.repeat_of ? `<div class="repeat-note"><b>Повтор после починки?</b> Такой же сбой уже был ${span(g.repeat_of.start, g.repeat_of.end)} (${esc(g.repeat_of.gid)}, ${nAppeals(g.repeat_of.n)}). В текстах «снова», «опять», «уже чинили». Это гипотеза — проверьте.</div>` : ""}
          </div>
          <div class="resolution">
            <h3>Резолюция</h3>
            <p>${esc(DEPT[g.department_id].name)}.${reg && !isQ ? ` ${esc(reg.sla)} (${esc(reg.id)}).` : ""}${isQ ? " Ответ по базе знаний." : ""}</p>
            <div class="route num">${esc(meta)}</div>
            ${alt ? `<div class="route num">Маршрут: ${alt}</div>` : ""}
            <div class="stamps">${g.repeat_of ? '<span class="stamp repeat">повтор</span>' : ""}${done ? '<span class="stamp ok">одобрено</span>' : '<span class="stamp gray">ждёт ответа</span>'}</div>
          </div>
        </div>
        <div class="block why">
          <div><h3>Почему вместе</h3><ul>${why.map(([t, ids]) => `<li ${ids.length ? `data-hl="${ids.join(" ")}"` : ""}>${esc(t)}</li>`).join("")}</ul></div>
          <div><h3>Почему не вместе</h3>${whyNot ? `<ul>${whyNot}</ul>` : '<div class="none">Похожих обращений, отвергнутых запретом по месту, нет</div>'}</div>
        </div>
        <div class="block"><h3>Обращения · ${n}</h3><table class="appeals" id="appeals"><tbody>${rows}</tbody></table></div>
      </article>
      <article class="sheet">
        <div class="answer">
          <div>
            <h3>${isQ ? "Ответ по базе знаний" : n > 1 ? "Ответ на группу" : "Ответ"}</h3>
            <div class="sub num">${n > 1 ? `Получат ${n} ${plural(n, "человек", "человека", "человек")}` : "Получит 1 человек"} · черновик: ${esc(D.meta.drafts)} · система ничего не отправляет сама</div>
            <label class="sr" for="draft">Текст ответа</label>
            <textarea id="draft" ${done ? "readonly" : ""}>${esc(done ? done.text : draft)}</textarea>
            ${edited && !done ? '<div class="edited">Изменено оператором · <button class="link" data-act="reset-draft">вернуть черновик</button></div>' : ""}
            <div class="sources">${sources.join("")}</div>
          </div>
          <div class="actions">
            ${done ? `<div class="approved-box"><b>Одобрено ${esc(done.at.slice(8, 10))}.${esc(done.at.slice(5, 7))} в ${esc(done.at.slice(11, 16))}</b>Ответ ${forAppeals(done.n)} отмечен готовым. Отправку делает оператор.</div>
              <button class="btn" data-act="unapprove">${icon("undo")}Вернуть в работу</button>`
              : `<button class="btn primary" data-act="approve">${icon("check")}${n > 1 ? `Одобрить для всех ${n}` : "Одобрить ответ"}</button><div class="hint">Отметит ${n > 1 ? "обращения" : "обращение"} отвеченным</div>`}
            <div class="danger-zone">
              <label for="reassign">Не наш отдел? Переназначить</label>
              <select id="reassign" ${done ? "disabled" : ""}><option value="">Выберите отдел…</option>${deptOptions}</select>
              ${g.reassignedFrom ? `<button class="link" data-act="unreassign">Вернуть в «${esc(SHORT[g.reassignedFrom])}»</button>` : ""}
              ${g.excludedFrom ? `<button class="link" data-act="include">Вернуть в группу ${esc(g.excludedFrom)}</button>` : ""}
            </div>
          </div>
        </div>
      </article>
      </article>`;
  }

  // ---- Руководство -------------------------------------------------------------------------
  function renderMgmt(all) {
    const m = D.meta;
    const repeats = D.problems.filter((p) => p.repeat).length;
    const byDept = {};
    for (const d of D.departments) byDept[d.id] = { appeals: 0, inProblems: 0, problems: 0, repeats: 0, pending: 0 };
    for (const a of D.appeals) { const d = byDept[a.route.department_id]; d.appeals++; if (a.problem_id) d.inProblems++; }
    for (const p of D.problems) { byDept[p.department_id].problems++; if (p.repeat) byDept[p.department_id].repeats++; }
    for (const g of all) if (!isDone(g)) byDept[g.department_id].pending++;
    const max = Math.max(...Object.values(byDept).map((x) => x.appeals));
    const cell = (v) => `<td class="num ${v ? "" : "zero"}">${v}</td>`;
    const order = [...D.departments].sort((a, b) => (a.id === "UNKNOWN") - (b.id === "UNKNOWN") || byDept[b.id].appeals - byDept[a.id].appeals);
    const rows = order.map((d) => { const x = byDept[d.id];
      return `<tr class="clickable ${ui.mgmtDept === d.id ? "sel" : ""}" data-mdept="${d.id}"><td>${esc(d.name)}</td>
        <td class="num"><span class="bar" style="width:${Math.max(2, Math.round((x.appeals / max) * 96))}px"></span>${x.appeals}</td>${cell(x.inProblems)}${cell(x.problems)}${cell(x.repeats)}${cell(x.pending)}</tr>`; }).join("");
    const tot = Object.values(byDept).reduce((s, x) => ({ appeals: s.appeals + x.appeals, inProblems: s.inProblems + x.inProblems, problems: s.problems + x.problems, repeats: s.repeats + x.repeats, pending: s.pending + x.pending }), { appeals: 0, inProblems: 0, problems: 0, repeats: 0, pending: 0 });

    const probs = D.problems.filter((p) => !ui.mgmtDept || p.department_id === ui.mgmtDept);
    const shown = ui.showAll ? probs : probs.slice(0, 10);
    const cards = shown.map((p, i) => problemCard(p, i + 1)).join("");
    document.getElementById("main").innerHTML = `
      <div class="mgmt">
        <div class="mgmt-head"><h1>Системные проблемы</h1>
          <p class="num">${m.n_appeals} обращений за ${span(D.appeals[0].date, m.last_appeal)} сведены в <b>${m.n_problems} ${plural(m.n_problems, "проблему", "проблемы", "проблем")}</b>: в них ${m.n_in_problems} обращений, остальные — одиночные. Повтор после починки: <b>${repeats}</b>. Связи — гипотезы с обоснованием; подтверждает человек.</p></div>
        <table class="ledger"><thead><tr><th>Отдел</th><th>Обращений</th><th>В проблемах</th><th>Проблем</th><th>Повторов</th><th>Ждут ответа</th></tr></thead>
          <tbody>${rows}</tbody><tfoot><tr><td>Всего</td><td class="num">${tot.appeals}</td><td class="num">${tot.inProblems}</td><td class="num">${tot.problems}</td><td class="num">${tot.repeats}</td><td class="num">${tot.pending}</td></tr></tfoot></table>
        <div class="reg-head"><h2>Реестр по приоритету</h2><span>${ui.mgmtDept ? esc(DEPT[ui.mgmtDept].name) + " · " : ""}${probs.length} ${plural(probs.length, "проблема", "проблемы", "проблем")} · приоритет = объём × свежесть × охват × повтор</span>
          ${ui.mgmtDept ? '<button class="link" data-act="mgmt-all">Все отделы</button>' : ""}</div>
        ${cards || '<div class="empty"><b>У отдела нет системных проблем</b>Все его обращения одиночные.</div>'}
        ${probs.length > 10 ? `<button class="btn small" data-act="show-all" style="margin-top:4px">${ui.showAll ? "Свернуть" : `Показать все ${probs.length}`}</button>` : ""}
      </div>`;
  }

  function problemCard(p, rank) {
    const open = !!ui.open[p.problem_id];
    const rev = S.reviewed[p.problem_id];
    const inc = p.n_incidents ? `${p.n_incidents} ${plural(p.n_incidents, "инцидент", "инцидента", "инцидентов")} · ` : "";
    const places = p.places.length ? p.places.join("; ") : p.building || "место не указано";
    return `<article class="pcard ${p.repeat ? "flag" : ""}">
      <div class="ptop">
        <div class="rank num">№ ${rank}<br>${esc(p.problem_id)}</div>
        <div>
          <h3>${esc(p.title)}${p.repeat ? '<span class="stamp repeat">повтор после починки</span>' : ""}${rev ? `<span class="stamp ${rev === "ok" ? "ok" : "gray"}">${rev === "ok" ? "подтверждено" : "требует проверки"}</span>` : ""}</h3>
          <div class="scale num"><b>${nAppeals(p.size)}</b> · ${inc}${esc(places)} · ${p.period ? span(p.period[0], p.period[1]) : ""}</div>
          <p class="rec"><b>Рекомендация.</b> ${esc(p.recommendation)}</p>
        </div>
        <div class="pside resolution">
          <h3>Резолюция</h3>
          <div><div class="k">Ответственный</div><div class="dept">${esc(DEPT[p.department_id].name)}</div></div>
          ${p.regulation ? `<div><div class="k">Регламент</div>${esc(p.regulation.id)} · ${esc(p.regulation.sla)}</div>` : ""}
          <div><div class="k">Прецедент</div>${p.precedent ? `${esc(p.precedent.id)} · ${esc(p.precedent.title)}` : "не найдено"}</div>
          <div class="btnrow"><button class="btn small" data-review="${p.problem_id}" data-v="ok">Подтвердить</button><button class="btn small" data-review="${p.problem_id}" data-v="check">Требует проверки</button></div>
        </div>
      </div>
      ${open ? `<div class="pmore">
        <div class="quotes">${p.quotes.map((q) => `<q><span>${esc(q.id)}</span>${esc(q.text)}</q>`).join("")}</div>
        <div class="why" style="display:grid;grid-template-columns:1fr 1fr;gap:16px">
          <div><h3 style="font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute);margin-bottom:6px">Почему вместе</h3><ul>
            ${p.building ? `<li>Одно здание: ${esc(p.building)}; второе здание в группу не допускается</li>` : "<li>Место не указано ни у одного обращения: объединены по смыслу и времени</li>"}
            ${p.min_similarity != null ? `<li>Сходство текстов не ниже ${p.min_similarity.toFixed(2)}</li>` : ""}
            ${p.place_not_specified_ids.length ? `<li>Без места, привязаны с отрывом: ${esc(p.place_not_specified_ids.join(", "))}</li>` : ""}</ul></div>
          <div><h3 style="font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute);margin-bottom:6px">Почему не вместе</h3>
            ${p.why_not.length ? `<ul>${p.why_not.map((w) => `<li><span class="ref">${esc(w.ref)}</span> · ${esc(w.place)} · сходство ${w.similarity.toFixed(2)}, но ${esc(w.reason)}</li>`).join("")}</ul>` : '<div class="none">Отвергнутых запретом по месту нет</div>'}</div>
        </div>
        <div class="ids"><b>Исходные ID:</b> ${esc(p.appeal_ids.join(", "))}</div>
        <div><button class="link" data-goto="${p.problem_id}">Открыть в очереди отдела →</button></div>
      </div>` : ""}
      <button class="toggle" data-open="${p.problem_id}" aria-expanded="${open}">${open ? "Свернуть" : "Цитаты, основания, исходные ID"}</button>
    </article>`;
  }

  // ---- Рендер и события --------------------------------------------------------------------
  function render() {
    const all = groups();
    renderNav(all);
    if (ui.role === "operator") renderOperator(all); else renderMgmt(all);
  }

  function select(gid) { ui.sel = gid; render(); document.getElementById("doc")?.scrollTo(0, 0); }

  function nextPending(after) {
    const list = filtered(groups()).filter((g) => !isDone(g) && g.gid !== after);
    return list[0]?.gid || null;
  }

  document.addEventListener("click", (e) => {
    const t = e.target.closest("button, tr[data-mdept]");
    if (!t) return;
    const all = groups();
    const g = all.find((x) => x.gid === ui.sel);
    if (t.dataset.role) { ui.role = t.dataset.role; history.replaceState(null, "", ui.role === "mgmt" ? "#mgmt" : "#"); return render(); }
    if (t.dataset.dept) {
      if (ui.role === "operator") { ui.dept = t.dataset.dept; ui.sel = null; } else ui.mgmtDept = ui.mgmtDept === t.dataset.dept ? null : t.dataset.dept;
      return render();
    }
    if (t.dataset.mdept) { ui.mgmtDept = ui.mgmtDept === t.dataset.mdept ? null : t.dataset.mdept; return render(); }
    if (t.dataset.filter) { ui.filter = t.dataset.filter; ui.sel = null; return render(); }
    if (t.dataset.gid) return select(t.dataset.gid);
    if (t.dataset.open) { ui.open[t.dataset.open] = !ui.open[t.dataset.open]; return render(); }
    if (t.dataset.review) {
      const p = t.dataset.review, v = t.dataset.v;
      S.reviewed[p] = S.reviewed[p] === v ? undefined : v; logAct("review", { problem: p, verdict: v }); return render();
    }
    if (t.dataset.goto) {
      const p = PROBLEM[t.dataset.goto];
      const first = all.filter((x) => x.problem_id === p.problem_id).sort((a, b) => score(b) - score(a))[0];
      Object.assign(ui, { role: "operator", dept: first?.department_id || p.department_id, filter: "all", sel: first?.gid || null });
      history.replaceState(null, "", "#");
      return render();
    }
    if (t.dataset.exclude && g) {
      S.excluded[t.dataset.exclude] = g.gid; logAct("exclude", { appeal: t.dataset.exclude, from: g.gid });
      toast(`${t.dataset.exclude} вынесено в отдельную группу. Отменить — в его карточке.`); return render();
    }
    switch (t.dataset.act) {
      case "approve": {
        const text = document.getElementById("draft").value.trim();
        if (!text) return toast("Ответ пустой — напишите текст перед одобрением.");
        S.approved[g.gid] = { at: new Date().toISOString(), text, n: g.ids.length, ids: g.ids };
        logAct("approve", { group: g.gid, n: g.ids.length });
        const next = nextPending(g.gid);
        toast(`Ответ одобрен ${forAppeals(g.ids.length)}. Система ничего не отправляет сама.`);
        return select(next || g.gid);
      }
      case "unapprove": delete S.approved[g.gid]; logAct("unapprove", { group: g.gid }); return render();
      case "reset-draft": delete S.drafts[g.gid]; save(); return render();
      case "unreassign": delete S.reassigned[g.gid]; logAct("unreassign", { group: g.gid }); ui.dept = g.reassignedFrom; return render();
      case "include": delete S.excluded[g.ids[0]]; logAct("include", { appeal: g.ids[0], to: g.excludedFrom }); ui.sel = g.excludedFrom; return render();
      case "intake": ui.intake = !ui.intake; ui.intakeMsg = ""; render(); return document.getElementById("intake-text")?.focus();
      case "intake-cancel": ui.intake = false; return render();
      case "intake-send": return sendIntake();
      case "show-all": ui.showAll = !ui.showAll; return render();
      case "mgmt-all": ui.mgmtDept = null; return render();
      case "export": return exportAll();
      case "upload": return document.getElementById("file").click();
    }
  });

  document.addEventListener("input", (e) => {
    if (e.target.id === "q") {
      ui.q = e.target.value; const pos = e.target.selectionStart; render();
      const q = document.getElementById("q"); q.focus(); q.setSelectionRange(pos, pos);
    }
    if (e.target.id === "draft" && ui.sel) { S.drafts[ui.sel] = e.target.value; save(); }
  });

  document.addEventListener("change", async (e) => {
    if (e.target.id === "reassign" && e.target.value && ui.sel) {
      const to = e.target.value, from = ui.sel;
      S.reassigned[from] = to; logAct("reassign", { group: from, to });
      toast(`Группа ${from} передана: ${DEPT[to].name}.`);
      ui.sel = nextPending(from); return render();
    }
    if (e.target.id === "file" && e.target.files[0]) {
      const f = e.target.files[0];
      try {
        const r = await fetch("api/upload", { method: "POST", body: f });
        if (!r.ok) throw new Error(String(r.status));
        location.reload();
      } catch {
        toast(`Файл «${f.name}» не загружен: разбор нового CSV делает локальный сервер UniPulse, он сейчас не запущен.`);
      }
      e.target.value = "";
    }
  });

  // Подсветка: наведение на основание выделяет связанные обращения, остальное приглушается
  document.addEventListener("mouseover", (e) => {
    const li = e.target.closest("[data-hl]"), table = document.getElementById("appeals");
    if (!table) return;
    table.classList.toggle("dim", !!li);
    const ids = li ? new Set(li.dataset.hl.split(" ")) : new Set();
    table.querySelectorAll("tr").forEach((tr) => tr.classList.toggle("hl", ids.has(tr.dataset.id)));
  });

  async function sendIntake() {
    const text = document.getElementById("intake-text").value.trim();
    if (!text) { ui.intakeMsg = "!Напишите текст обращения."; return render(); }
    ui.intakeMsg = "Разбираю…"; render();
    document.getElementById("intake-text").value = text;
    try {
      const r = await fetch("api/appeal", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
      if (!r.ok) throw new Error(String(r.status));
      const res = await r.json();
      ui.intakeMsg = res.message || "Разобрано.";
      if (res.group) { ui.dept = res.department_id || ui.dept; ui.sel = res.group; }
      ui.intake = false; render(); toast(ui.intakeMsg);
    } catch {
      ui.intakeMsg = "!Живой разбор работает, когда запущен локальный сервер UniPulse. Сейчас открыт демо-набор без сервера.";
      render(); document.getElementById("intake-text").value = text;
    }
  }

  function exportAll() {
    const all = groups();
    const gOf = {}; for (const g of all) for (const id of g.ids) gOf[id] = g;
    const head = ["id", "date", "intent", "department_id", "problem_id", "incident_id", "group", "status", "answer"];
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const lines = [head.join(",")];
    for (const a of D.appeals) {
      const g = gOf[a.id], ap = g && S.approved[g.gid];
      lines.push([a.id, a.date, a.intent, g?.department_id, S.excluded[a.id] ? "" : a.problem_id, S.excluded[a.id] ? "" : a.incident_id, g?.gid,
        ap ? "одобрено" : "ждёт ответа", ap ? ap.text : ""].map(q).join(","));
    }
    download("unipulse_decisions.csv", "﻿" + lines.join("\n"), "text/csv");
    download("unipulse_actions.json", JSON.stringify({ exported: new Date().toISOString(), source: D.meta.source, ...S }, null, 2), "application/json");
    toast("Скачаны unipulse_decisions.csv и unipulse_actions.json.");
  }
  function download(name, body, type) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([body], { type: type + ";charset=utf-8" }));
    a.download = name; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  if (location.hash === "#mgmt") ui.role = "mgmt";
  render();
})();
