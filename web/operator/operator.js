/* Рабочее место отдела UniPulse (11.12, третий проход — привычный чат).
   Две колонки. Слева — очередь: по времени или группами (переключатель).
   В центре — переписка и поле ввода внизу; над полем «Кому»: этот студент и похожие из группы, можно отметить нужных.
   Над полем — плашка «Ответ модели»: свёрнута — начало текста и «Вставить», раскрыта — сноски, источники, проверка.
   Система сама ничего не отправляет: ответ уходит только по кнопке оператора и пишется в журнал /api/actions
   (reply — одному студенту, approve — нескольким из группы; exclude, reassign — как раньше). */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const MASK_L = { "ФИО": "ФИО", "ТЕЛЕФОН": "телефон", "EMAIL": "email", "ЗАЧЁТКА": "№ зачётки", "ГРУППА": "группа", "ДОКУМЕНТ": "документ" };
  const masked = (s) => esc(s).replace(/&lt;([А-ЯЁA-Z]+)&gt;/g, (_, k) => `<span class="mask" title="Скрыто до обработки: в модель и в интерфейс не попадает">[${MASK_L[k] || k.toLowerCase()}]</span>`);
  const plainMasked = (s) => String(s ?? "").replace(/<([А-ЯЁA-Z]+)>/g, "$1");
  const pad = (n) => String(n).padStart(2, "0");
  const parse = (s) => new Date(String(s).replace(" ", "T"));
  const when = (s) => { const d = parse(s); return isNaN(d) ? "" : `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
  const sentAt = (iso) => {
    const d = new Date(iso); if (isNaN(d)) return "";
    const t = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    return d.toDateString() === new Date().toDateString() ? `сегодня в ${t}` : `${pad(d.getDate())}.${pad(d.getMonth() + 1)} в ${t}`;
  };
  const plural = (n, a, b, c) => { const x = n % 100, y = n % 10; return x > 10 && x < 20 ? c : y > 1 && y < 5 ? b : y === 1 ? a : c; };
  const students = (n) => `${n} ${plural(n, "студент", "студента", "студентов")}`;
  const toStudents = (n) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? "студенту" : "студентам"}`;
  const INTENT = { complaint: "жалоба", question: "вопрос", request: "просьба", unknown: "тип не определён" };
  const what = (title) => { const t = String(title || ""); const i = t.indexOf(" — "); return i > 0 ? t.slice(0, i) : t; };
  const short = (pl) => String(pl || "").replace(/^Корпус \d+, /, "");

  let D = null, live = false, version = null, actions = [];
  let dept = null, tab = "todo", mode = "appeal", cur = null;
  let reassignOpen = false, ansOpen = false; // ansOpen — плашка «Ответ модели» раскрыта
  let view = localStorage.getItem("unipulse.op.view") === "groups" ? "groups" : "time"; // «По времени» / «Группами»
  const edits = {};              // черновик в поле ввода по ключу выбора (A:id / G:gid)
  const openGroups = new Set();  // группы слева, раскрытые полностью
  let rcpt = new Set();          // кому уйдёт ответ

  /* ── данные и журнал ── */
  async function getJSON(u) { const r = await fetch(u, { cache: "no-store" }); if (!r.ok) throw new Error(r.status); return r.json(); }
  function loadScript(src) { return new Promise((ok, no) => { const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = no; document.head.appendChild(s); }); }
  async function load() {
    try { D = await getJSON("/api/data"); live = true; version = D.data_version; actions = (await getJSON("/api/actions")).actions || []; }
    catch (e) { live = false; try { await loadScript("../data/demo.js"); D = window.UNIPULSE_DATA; } catch (_) { D = null; } }
  }
  async function post(a) {
    actions.push(Object.assign({ at: new Date().toISOString() }, a));
    if (!live) return;
    try { await fetch("/api/actions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(a) }); }
    catch (e) { toast("Сервер не ответил — действие не сохранено"); }
  }
  function toast(t) { const el = $("#toast"); el.textContent = t; el.classList.add("on"); clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.remove("on"), 2600); }

  let M = null; // производное состояние, пересчитывается в render()
  function derive() {
    const byId = new Map(D.appeals.map((a) => [a.id, a]));
    const gById = new Map(D.groups.map((g) => [g.gid, g]));
    const answered = {}, moved = {}, excluded = new Set();
    actions.forEach((x) => {
      if (x.type === "reply" || x.type === "approve")
        (x.appeal_ids || []).forEach((id) => (answered[id] = answered[id] || []).push({ text: x.text || "", at: x.at, group: x.type === "approve" ? x.target : null }));
      if (x.type === "reassign") moved[x.target] = x.to;
      if (x.type === "exclude") (x.appeal_ids || []).forEach((i) => excluded.add(i));
    });
    const members = (g) => g.appeal_ids.filter((id) => !excluded.has(id) && byId.has(id));
    const groupOf = (a) => { if (excluded.has(a.id)) return null; const g = gById.get(a.gid); return g && members(g).length > 1 ? g : null; };
    const ownerA = (a) => moved[a.id] || (!excluded.has(a.id) && moved[a.gid]) || a.route?.department_id || "UNKNOWN";
    const ownerG = (g) => moved[g.gid] || g.department_id;
    const repeatOf = (a) => gById.get(a.gid)?.repeat_of || null;
    const pById = new Map((D.problems || []).map((p) => [p.problem_id, p]));
    return { byId, gById, pById, answered, moved, excluded, members, groupOf, ownerA, ownerG, repeatOf };
  }
  const isDone = (id) => !!M.answered[id];

  function deptAppeals() {
    const all = D.appeals.filter((a) => M.ownerA(a) === dept);
    const todo = all.filter((a) => !isDone(a.id)).sort((a, b) => (b.id.startsWith("NEW-") - a.id.startsWith("NEW-")) || (b.date > a.date ? 1 : -1));
    const lastAt = (a) => M.answered[a.id].slice(-1)[0].at || "";
    const done = all.filter((a) => isDone(a.id)).sort((a, b) => (lastAt(b) > lastAt(a) ? 1 : -1));
    return { todo, done };
  }
  function deptGroups() {
    return D.groups.filter((g) => M.ownerG(g) === dept).map((g) => {
      const ids = M.members(g), open = ids.filter((id) => !isDone(id));
      return ids.length > 1 ? { g, ids, open } : null;
    }).filter((x) => x && x.open.length > 1)
      .sort((a, b) => (b.open.some((i) => i.startsWith("NEW-")) - a.open.some((i) => i.startsWith("NEW-"))) || (!!b.g.repeat_of - !!a.g.repeat_of) || b.open.length - a.open.length);
  }

  /* ── слева ── */
  function renderDepts() {
    const counts = {};
    D.appeals.forEach((a) => { if (!isDone(a.id)) { const o = M.ownerA(a); counts[o] = (counts[o] || 0) + 1; } });
    $("#dept").innerHTML = D.departments.map((d) => `<option value="${esc(d.id)}" ${d.id === dept ? "selected" : ""}>${esc(d.name)}${counts[d.id] ? ` · ${counts[d.id]}` : ""}</option>`).join("");
  }
  const cleanPlace = (l) => String(l || "").replace(/^корпус не указан,\s*/i, "").replace(/^место не указано$/, "");
  const placeOf = (a) => short(cleanPlace(a.location?.label));
  const fullPlace = (a) => cleanPlace(a.location?.label);
  const groupPlace = (g) => short(cleanPlace((g.places || []).filter((p) => cleanPlace(p)).slice(-1)[0]));
  const groupTitle = (g) => { const pl = groupPlace(g); return what(g.title) + (pl ? ` — ${pl}` : ""); };
  const snippet = (t, n) => { t = plainMasked(t).replace(/\s+/g, " ").trim(); return t.length > n ? t.slice(0, n - 1).trimEnd() + "…" : t; };
  function itemHTML(a, meta, cls, tag) {
    return `<button class="it ${cls || ""}" data-appeal="${esc(a.id)}" aria-current="${mode === "appeal" && cur === a.id}">
      <span class="tx"><b>${masked(a.text)}</b><span class="meta">${esc(meta)}${tag ? `<i class="tag">${esc(tag)}</i>` : ""}</span></span></button>`;
  }
  const fresh = (a) => (a.id.startsWith("NEW-") && tab === "todo" ? "fresh" : "");
  function renderList() {
    const { todo, done } = deptAppeals();
    document.querySelectorAll("[data-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === view)));
    $("#sub").innerHTML = tab === "todo"
      ? `<span>Ждут ответа: ${todo.length}</span>${done.length ? `<button class="lnk quiet" data-tab="done">Отвеченные · ${done.length}</button>` : ""}`
      : `<span>Отвеченные: ${done.length}</span><button class="lnk quiet" data-tab="todo">← Ждут ответа</button>`;
    let html = "";
    if (tab === "done") {
      html = done.length ? done.map((a) => itemHTML(a, `отвечено ${sentAt(M.answered[a.id].slice(-1)[0].at)}`)).join("")
        : `<div class="empty-list">Пока никому не ответили.</div>`;
    } else if (!todo.length) {
      html = `<div class="empty-list">Все обращения отвечены. Новые появятся здесь сами.</div>`;
    } else if (view === "time") {
      // все подряд, новые сверху (метку «в группе · N» убрали 11.12 по просьбе пользователя — группы видны в режиме «Группами»)
      html = todo.map((a) => itemHTML(a, [placeOf(a), when(a.date)].filter(Boolean).join(" · "), fresh(a))).join("");
    } else {
      const gs = deptGroups(), inGroup = new Set();
      gs.forEach(({ open }) => open.forEach((id) => inGroup.add(id)));
      html += gs.map(({ g, open }) => {
        const list = open.map((id) => M.byId.get(id)).sort((x, y) => (y.id.startsWith("NEW-") - x.id.startsWith("NEW-")) || (y.date > x.date ? 1 : -1));
        // открытая группа: у студентов кружки выбора (чёрный — получит ответ), клик по строке — выбрать/снять,
        // клик по заголовку — выбрать всех / снять всех
        const active = mode === "group" && cur === g.gid;
        const full = active || openGroups.has(g.gid) || list.length <= 4 || list.some((a) => mode === "appeal" && a.id === cur && list.indexOf(a) >= 3);
        const shown = full ? list : list.slice(0, 3);
        const on = active || (mode === "appeal" && open.includes(cur));
        const nSel = open.filter((id) => rcpt.has(id)).length, allSel = nSel === open.length;
        const pickItem = (a) => `<button class="it pickable ${rcpt.has(a.id) ? "sel" : ""}" data-rc="${esc(a.id)}" aria-pressed="${rcpt.has(a.id)}" title="${rcpt.has(a.id) ? "Не отвечать этому студенту" : "Ответить и этому студенту"}">
            <span class="circ"></span><span class="tx"><b>${masked(a.text)}</b><span class="meta">${esc(when(a.date))}</span></span></button>`;
        return `<div class="grp ${on ? "on" : ""}">
          <button class="gh2" data-group="${esc(g.gid)}" aria-current="${active}" title="${active ? (allSel ? "Снять выбор со всех" : "Выбрать всех") : "Открыть группу и ответить всем"}">
            <span class="cnt">${open.length}</span><span class="tx"><b>${esc(groupTitle(g))}</b><span>${active ? `выбрано ${nSel} из ${open.length} · ${allSel ? "снять всех" : "выбрать всех"}` : `${esc(students(open.length))} пишут об одном`}</span></span></button>
          <div class="mem">${shown.map((a) => (active ? pickItem(a) : itemHTML(a, when(a.date), fresh(a)))).join("")}
            ${list.length > shown.length ? `<button class="more" data-more="${esc(g.gid)}">ещё ${list.length - shown.length}</button>` : ""}</div>
        </div>`;
      }).join("");
      const singles = todo.filter((a) => !inGroup.has(a.id));
      if (singles.length) {
        if (gs.length) html += `<div class="sec">Без группы</div>`;
        html += singles.map((a) => itemHTML(a, [placeOf(a), when(a.date)].filter(Boolean).join(" · "), fresh(a))).join("");
      }
    }
    $("#list").innerHTML = html;
  }

  /* ── центр: только чтение ── */
  /* Источники ответа: что взято из регламента, положения, данных системы; фразы в тексте помечаются [1], [2]… */
  const dm = (x) => { const d = parse(x); return isNaN(d) ? "" : `${pad(d.getDate())}.${pad(d.getMonth() + 1)}`; };
  function sourcesOf(d) {
    const g = d.g, out = [];
    if (!g) return out;
    (g.kb || []).filter((k) => k.cited).forEach((k) => out.push({ kind: "Положение", title: `${k.title}, п. ${k.num}`, fact: k.text, match: [k.text, `п. ${k.num}`] }));
    if (g.regulation) out.push({ kind: "Регламент", title: g.regulation.title, fact: g.regulation.sla, more: g.regulation.text, match: [g.regulation.sla, `«${g.regulation.title}»`] });
    const a0 = M.byId.get(d.a?.id || M.members(g)[0]), p = a0 && M.pById.get(a0.problem_id);
    if (p && p.size > 1) out.push({ kind: "Данные системы", title: `Обращений по этой проблеме: ${p.size}`, fact: `Все обращения по этой проблеме за всё время${p.building ? ` (${p.building})` : ""} — не только те, что сейчас в группе.`, match: [/уже\s+\d+\s+обращени[а-яё]*/i] });
    if (g.repeat_of) out.push({ kind: "Повтор", title: `Здесь уже чинили ${dm(g.repeat_of.start)}`, fact: `${g.repeat_of.gap_days} дн. назад был такой же сбой в том же месте, студенты пишут «снова», «опять».`, match: [/[^.!?]*повтор[^.!?]*/i] });
    if (g.precedent) out.push({ kind: "Похожий случай", title: g.precedent.title, fact: `${g.precedent.location ? g.precedent.location + ": " : ""}${g.precedent.resolution}, решён за ${g.precedent.days} дн.`, note: "Подсказка вам — в ответ студенту не вошло." });
    return out;
  }
  // разметить текст: найти каждую фразу источника, пронумеровать по порядку появления
  function citeText(text, srcs) {
    const low = text.toLowerCase(), ranges = [];
    srcs.forEach((s, i) => {
      for (const m of s.match || []) {
        let at = -1, len = 0;
        if (m instanceof RegExp) { const r = m.exec(text); if (r) { at = r.index + (r[0].length - r[0].trimStart().length); len = r[0].trim().length; } }
        else if (m) { at = low.indexOf(String(m).toLowerCase()); len = String(m).length; }
        if (at >= 0 && len && !ranges.some((x) => at < x.to && at + len > x.from)) { ranges.push({ from: at, to: at + len, i }); break; }
      }
    });
    ranges.sort((x, y) => x.from - y.from);
    const order = []; ranges.forEach((r) => order.includes(r.i) || order.push(r.i));
    srcs.forEach((_, i) => order.includes(i) || order.push(i));
    const num = (i) => order.indexOf(i) + 1;
    let html = "", pos = 0;
    ranges.forEach((r) => { html += esc(text.slice(pos, r.from)) + `<mark class="cite" data-s="${num(r.i)}">${esc(text.slice(r.from, r.to))}<sup>${num(r.i)}</sup></mark>`; pos = r.to; });
    html += esc(text.slice(pos));
    return { html, list: order.map((i) => Object.assign({ n: num(i), cited: ranges.some((r) => r.i === i) }, srcs[i])) };
  }
  function checksHTML(checks) {
    if (checks && checks.length) return `<div class="checks warn"><b>Проверка нашла:</b>${checks.map((c) => `<span>! ${esc(c)}</span>`).join("")}</div>`;
    return `<div class="checks"><b>Проверено кодом</b><span>✓ нет личных данных</span><span>✓ сроки и числа только из источников</span><span>✓ без обещаний сверх регламента</span></div>`;
  }
  const deptName = (id) => D.departments.find((d) => d.id === id)?.name || id;
  function replyBubbles(list) {
    return (list || []).map((r) => `<div class="msg me"><span class="who">Вы · ${esc(sentAt(r.at))}${r.n > 1 ? ` · ${esc(toStudents(r.n))}` : ""}</span><span class="bub">${esc(r.text)}</span></div>`).join("");
  }
  const repeatLine = (rp) => {
    if (!rp) return "";
    const d = parse(rp.start), day = isNaN(d) ? "" : ` ${pad(d.getDate())}.${pad(d.getMonth() + 1)}`;
    return `<span class="sys">Повторная жалоба: здесь уже чинили${day}${rp.gap_days != null ? `, ${rp.gap_days} дн. назад` : ""}.</span>`;
  };
  const noteText = (n) => {
    n = String(n || "");
    if (/^Группа /.test(n)) return "";
    if (/^Без LLM: подставлен ближайший пункт/.test(n)) return "Проверьте, что пункт положения отвечает на вопрос.";
    return n.replace(/^Без LLM:\s*/, "");
  };
  /* живое обращение: что сделала система в момент поступления (шаги из POST /api/appeal) */
  /* Конвейер: каждый шаг — узел с иконкой, главным фактом крупно и деталями по клику.
     При первом открытии живого обращения шаги появляются по очереди (запоминаем в sessionStorage). */
  const IC = {
    mask: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
    think: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 17l.7 1.8 1.8.7-1.8.7L19 22l-.7-1.8-1.8-.7 1.8-.7z"/>',
    route: '<path d="M4 12h14"/><path d="M13 6l6 6-6 6"/>',
    link: '<path d="M10 13a5 5 0 0 0 7.07 0l3-3a5 5 0 0 0-7.07-7.07l-1 1"/><path d="M14 11a5 5 0 0 0-7.07 0l-3 3a5 5 0 0 0 7.07 7.07l1-1"/>',
    repeat: '<path d="M17 2l4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="M7 22l-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
    hyp: '<circle cx="12" cy="12" r="9"/><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
    split: '<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/>',
  };
  const icon = (k) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${IC[k]}</svg>`;
  const shown = new Set(JSON.parse(sessionStorage.getItem("unipulse.steps.shown") || "[]"));
  function stepNode(x, a) {
    const t = String(x.text || ""), det = x.detail || "";
    let ic = "think", title = x.step, fact = masked(t), cls = "", more = det;
    if (x.step === "Маскирование") {
      ic = "mask"; title = "Скрыли личные данные";
      fact = /не найдено/.test(t) ? "личных данных нет — текст ушёл в модель как есть" : masked(t);
      more = /не найдено/.test(t) ? "" : `В модель ушло: «${masked(det)}»`;
    } else if (x.step === "Понимание") {
      const [kind, place] = t.split("; место: ");
      title = "Поняли смысл";
      fact = `<span class="tag">${esc(kind)}</span>${place && place !== "не указано" ? `<span class="tag">${esc(place)}</span>` : `<span class="tag dim">место не указано</span>`}`;
      more = "";
    } else if (x.step === "Маршрут") {
      ic = "route"; title = "Выбрали отдел";
      const m = t.match(/^(.*) \(уверенность (\d+)%\)$/);
      if (m) fact = `<b class="big-f">${esc(m[1].replace(/ \(.*\)$/, ""))}</b><span class="meter"><i style="width:${m[2]}%"></i></span><span class="num">${m[2]}%</span>`;
      more = det ? `Другие варианты: ${det}` : "";
    } else if (x.step === "Связь") {
      ic = "link"; title = "Связали с похожими";
      const m = t.match(/«(.+?)»: было (\d+), стало (\d+)/);
      if (m) { fact = `<b class="big-f">${m[2]} → ${m[3]}</b><span>обращений в проблеме «${esc(m[1])}»</span>`; cls = "key"; }
      more = det ? det.split("; ").map((s) => "· " + s).join("<br>") : "";
      return node(ic, title, fact, cls, more, true);
    } else if (x.step === "Повтор после починки") {
      ic = "repeat"; title = "Поймали повтор"; cls = "hot";
      const m = t.match(/инцидент (\S+) от (\d{4})-(\d\d)-(\d\d) \((\d+) дн\. назад\)/);
      fact = m ? `<b class="big-f">снова через ${m[5]} дн.</b><span>здесь уже был инцидент ${esc(m[1])} от ${m[4]}.${m[3]} — проверить, устранена ли причина</span>` : masked(t);
      more = "";
    } else if (x.step === "Возможна общая причина") {
      ic = "hyp"; title = "Гипотеза: общая причина"; cls = "soft";
      const m = t.match(/^(.*) \(уверенность (\S+), гипотеза (\S+);/);
      fact = m ? `<span class="pill-soft">${esc(m[3])} · уверенность ${esc(m[2])}</span><span>${esc(m[1])} — карточки не объединены</span>` : masked(t);
    } else if (x.step === "Почему НЕ объединили") {
      ic = "split"; title = "Не склеили — и объяснили почему"; cls = "trap";
      const m = t.match(/^с «(.+?)» \((\S+)\): (.*)$/);
      const pr = m && D.problems.find((p) => p.problem_id === m[2]);
      const what = pr ? `${pr.title} · ${pr.size} обращ.` : m && m[1];
      fact = m ? `<span class="neq">≠</span><span class="q">«${masked(what)}»</span><span class="why">${masked(m[3])}</span>` : masked(t);
      more = "";
    }
    return node(ic, title, fact, cls, more);
  }
  function node(ic, title, fact, cls, more, open) {
    return `<li class="st ${cls}"><span class="st-ic">${icon(ic)}</span><div class="st-b"><span class="st-t">${esc(title)}</span><div class="st-f">${fact}</div>${
      more ? `<details class="st-more"${open ? "" : ""}><summary>основания</summary><div>${more}</div></details>` : ""}</div></li>`;
  }
  function stepsHTML(a) {
    const S = (a.steps || []).filter((x) => x.step !== "Черновик ответа" && x.step !== "Время");
    if (!S.length) return "";
    /* у ловушки «проектор в 305» сервер пишет «Почему НЕ объединили» сам; у обращения, прилипшего к проблеме,
       показываем ближайшего «соседа по месту с другой сутью» из why_not его группы — что НЕ склеено */
    if (!S.some((x) => x.step === "Почему НЕ объединили")) {
      const g = D.groups.find((x) => x.gid === a.gid);
      const w = (g?.why_not || []).find((w) => w.kind === "то же место, другая суть" && /ауд\./.test(w.place || ""));
      if (w) S.push({ step: "Почему НЕ объединили", text: `с «${w.text.replace(/\.$/, "")}» (${w.ref}): ${w.reason}` });
    }
    const tm = (a.steps || []).find((x) => x.step === "Время");
    const llm = (a.steps || []).find((x) => x.step === "Понимание")?.detail || "";
    const sec = (llm.match(/за ([\d.]+) с/) || [])[1];
    const anim = !shown.has(a.id);
    if (anim) { shown.add(a.id); sessionStorage.setItem("unipulse.steps.shown", JSON.stringify([...shown])); }
    return `<section class="pipe${anim ? " anim" : ""}">
      <header><b>Как система разобрала обращение</b><span>${/не ответила/.test(llm) ? "модель не успела — разобрано по правилам, уточнение подтянется само · "
        : sec && +sec >= 0.1 ? `модель ответила за ${esc(sec)} с · ` : ""}всё на сервере вуза, данные никуда не уходят</span></header>
      <ol>${S.map((x, i) => stepNode(x, a).replace('<li class="st', `<li style="--i:${i}" class="st`)).join("")}</ol>
    </section>`;
  }
  const KIND = { complaint: "Жалоба", question: "Вопрос", request: "Просьба" };
  const key = () => (mode === "group" ? "G:" : "A:") + cur;

  /* кто может получить ответ: в группе — все её студенты; у одиночного — он сам */
  function candidates() {
    if (mode === "group") { const g = M.gById.get(cur); return g ? M.members(g) : []; }
    const a = cur && M.byId.get(cur); if (!a) return [];
    const grp = M.groupOf(a);
    return grp ? [a.id, ...M.members(grp).filter((id) => id !== a.id && !isDone(id))] : [a.id];
  }
  function defaultRcpt() {
    if (mode === "group") return new Set(candidates().filter((id) => !isDone(id)));
    return new Set(cur ? [cur] : []);
  }

  function renderChat() {
    const el = $("#chat");
    if (mode === "group") return renderGroupChat(el);
    const a = cur && M.byId.get(cur);
    if (!a) { el.innerHTML = `<div class="blank"><b>Выберите обращение слева</b>Здесь будет переписка со студентом.</div>`; return; }
    const pl = fullPlace(a);
    el.innerHTML = `
      <div class="chat-h"><div class="t"><b>${esc(KIND[a.intent] || "Обращение")}${pl ? ` — ${esc(pl)}` : ""}</b></div>${reassignHTML()}</div>
      <div class="chat" id="chatbox">
        <div class="msg"><span class="who">Студент · ${esc(when(a.date))}</span><span class="bub">${masked(a.text)}</span></div>
        ${stepsHTML(a)}
        ${repeatLine(M.repeatOf(a))}
        ${replyBubbles((M.answered[a.id] || []).map((r) => Object.assign({}, r, { n: r.n })))}
      </div>`;
    const box = $("#chatbox"), anim = box.querySelector(".pipe.anim");
    box.scrollTop = anim ? 0 : box.scrollHeight;
    /* после появления шагов — плавно докрутить до последних (повтор, «не склеили»), если не влезают */
    if (anim) { const n = anim.querySelectorAll(".st").length, at = cur;
      setTimeout(() => { if (cur === at && box.isConnected) box.scrollTo({ top: box.scrollHeight, behavior: "smooth" }); }, n * 420 + 500); }
  }

  function renderGroupChat(el) {
    const g = M.gById.get(cur);
    if (!g) { mode = "appeal"; cur = null; return renderChat(); }
    const ids = M.members(g).sort((x, y) => (M.byId.get(x).date > M.byId.get(y).date ? 1 : -1));
    const places = [...new Set(ids.map((id) => fullPlace(M.byId.get(id))).filter(Boolean))];
    const ds = ids.map((id) => M.byId.get(id).date).sort();
    const day = (x) => { const d = parse(x); return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}`; };
    const span = day(ds[0]) === day(ds[ds.length - 1]) ? day(ds[0]) : `с ${day(ds[0])} по ${day(ds[ds.length - 1])}`;
    const whyText = `Все пишут об одном${places.length === 1 ? `, в одном месте (${places[0]})` : places.length ? ` (${places.slice(0, 3).join(", ")})` : ""}, ${span}.`;
    const replies = [];
    ids.forEach((id) => (M.answered[id] || []).forEach((r) => {
      const same = replies.find((x) => x.at === r.at && x.text === r.text);
      same ? same.n++ : replies.push(Object.assign({}, r, { n: 1 }));
    }));
    replies.sort((x, y) => (x.at > y.at ? 1 : -1));
    el.innerHTML = `
      <div class="chat-h"><div class="t">
        <b>${esc(groupTitle(g))}</b>
        <span>${esc(students(ids.length))} · ${esc(whyText)}</span></div>${reassignHTML()}</div>
      <div class="chat" id="chatbox">
        <span class="sys">Сообщения студентов — в списке слева. Отметьте кружками, кому ответить.</span>
        ${repeatLine(g.repeat_of)}
        ${replyBubbles(replies)}
      </div>`;
    const box = $("#chatbox"); box.scrollTop = box.scrollHeight;
  }

  /* поле ввода. Строку «Кому» убрали 11.12 по просьбе пользователя: из обращения ответ уходит этому студенту,
     из группы — отмеченным кружками в списке слева (по умолчанию всем, кто ещё ждёт ответа). */
  function renderRcpt() {
    const c = candidates(), n = c.filter((id) => rcpt.has(id)).length;
    $("#rcpt").innerHTML = "";
    $("#compose").hidden = !c.length;
    $("#edit").placeholder = mode === "group" ? (n ? `Ответ получат отмеченные: ${n}…` : "Отметьте студентов в списке слева") : "Напишите ответ…";
  }
  function syncCompose() {
    const ta = $("#edit"); ta.value = edits[key()] || ""; grow(ta);
    $("#send").disabled = false;
  }
  function grow(ta) { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, window.innerHeight * 0.38) + "px"; }

  /* ── справа: ответ модели ── */
  function reassignHTML() {
    return reassignOpen
      ? `<div class="reassign"><select id="to" aria-label="Передать в отдел">${D.departments.filter((d) => d.id !== dept).map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("")}</select>
          <button class="btn-o" id="move">Передать</button><button class="lnk" id="cancel">Отмена</button></div>`
      : `<button class="lnk quiet" id="notours">Не наш отдел — передать</button>`;
  }
  function modelDraft() {
    if (mode === "group") { const g = M.gById.get(cur); return g && { text: g.draft || "", src: g.draft_source, note: g.operator_note || "", checklist: g.checklist || [], g, checks: g.draft_checks || [] }; }
    const a = cur && M.byId.get(cur); if (!a) return null;
    const g = M.gById.get(a.gid);
    return { text: a.draft?.text || "", src: a.draft?.source, note: a.draft?.operator_note || g?.operator_note || "",
      checklist: a.draft?.checklist?.length ? a.draft.checklist : g?.checklist || [], g, a, checks: a.draft?.checks || [] };
  }
  /* Ответ модели — плашка над полем ввода: свёрнута — одна строка с началом текста и «Вставить»;
     раскрыта — весь текст со сносками, источники и проверка. */
  function renderAnswer() {
    const el = $("#ans"), d = modelDraft();
    el.hidden = !d || !candidates().length;
    if (el.hidden) { el.innerHTML = ""; return; }
    const note = noteText(d.note), c = citeText(d.text, sourcesOf(d));
    const nSrc = c.list.length;
    const head = `<div class="sugg-row">
        <button type="button" class="sugg-open" id="ans-toggle" aria-expanded="${ansOpen}">
          <span class="spark">✦</span>
          <span class="sugg-tx"><b>${d.text ? "Ответ готов" : "Ответ модели"}${nSrc ? ` · ${nSrc} ${plural(nSrc, "источник", "источника", "источников")}` : ""}${d.text && !(d.checks || []).length ? `<i class="ok">✓ проверен кодом</i>` : ""}</b>
            <span>${ansOpen ? (d.src && d.src !== "template" ? "Написан локальной моделью" : "Собран по шаблону") + " только из источников ниже — проверьте перед отправкой" : esc(snippet(d.text, 140)) || "Модель не подготовила ответ — напишите сами."}</span></span>
          <span class="chev">${ansOpen ? "Свернуть" : "Подробнее"}</span>
        </button>
        ${d.text ? `<button type="button" class="btn-o primary" id="insert">Вставить в ответ</button>` : ""}
      </div>`;
    if (!ansOpen) { el.innerHTML = head; el.classList.remove("open"); return; }
    el.classList.add("open");
    el.innerHTML = head + `<div class="sugg-body">
        ${d.text ? `<div class="ans-text">${c.html}</div>` : ""}
        ${note || d.checklist.length ? `<div class="ans-note">${esc(note)}${d.checklist.length ? `<ul>${d.checklist.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>` : ""}
        ${nSrc ? `<div class="srcs"><div class="srcs-h">На чём основан ответ</div><div class="srcs-grid">
          ${c.list.map((x) => `<div class="srcc ${x.cited ? "" : "aside"}" data-s="${x.n}">
            <span class="n">${x.n}</span><div><i>${esc(x.kind)}</i><b>${esc(x.title)}</b><span>${esc(x.fact)}</span>
            ${x.more ? `<details><summary>полный текст</summary><span>${esc(x.more)}</span></details>` : ""}
            ${x.note ? `<em>${esc(x.note)}</em>` : ""}</div></div>`).join("")}
        </div></div>` : ""}
        ${d.text ? checksHTML(d.checks) : ""}
      </div>`;
  }

  function sideStatus() {
    const s = $("#src");
    s.hidden = live;
    s.lastElementChild.textContent = "демо-файл: ответы не сохраняются";
  }
  function render() { M = derive(); renderDepts(); renderList(); renderChat(); renderRcpt(); syncCompose(); renderAnswer(); sideStatus(); }

  /* ── действия ── */
  function select(m, id) {
    mode = m; cur = id; reassignOpen = false; ansOpen = false; M = derive(); rcpt = defaultRcpt();
    if (id) history.replaceState(null, "", "#" + encodeURIComponent(id));
    render();
    if (m === "appeal") document.querySelector(`.it[data-appeal="${CSS.escape(id || "")}"][aria-current="true"]`)?.scrollIntoView({ block: "nearest" });
  }
  const selectAppeal = (id) => select("appeal", id);
  const selectGroup = (gid) => { tab = "todo"; view = "groups"; select("group", gid); }; // выбор студентов — только в режиме «Группами»
  function nextAppeal(skip) {
    const { todo } = deptAppeals();
    return todo.find((a) => a.id !== skip)?.id || null;
  }
  async function sendDraft() {
    const ta = $("#edit"), text = ta.value.trim();
    if (!text) return toast("Напишите ответ или вставьте ответ модели");
    const ids = candidates().filter((id) => rcpt.has(id));
    if (!ids.length) return toast("Отметьте, кому отправить");
    if (ids.length === 1) await post({ type: "reply", target: ids[0], appeal_ids: ids, text, department_id: dept });
    else {
      const gid = mode === "group" ? cur : M.groupOf(M.byId.get(cur))?.gid || cur;
      await post({ type: "approve", target: gid, appeal_ids: ids, text, department_id: dept });
    }
    delete edits[key()];
    toast(ids.length === 1 ? "Ответ отправлен студенту" : `Отправлено ${toStudents(ids.length)} — каждому отдельно`);
    M = derive(); rcpt = defaultRcpt();
    if (mode === "group" && !rcpt.size) rcpt = new Set();
    render();
  }
  async function reassign(to) {
    const ids = mode === "group" ? M.members(M.gById.get(cur)) : [cur];
    await post({ type: "reassign", target: cur, appeal_ids: ids, from: dept, to });
    toast(`Передано: ${deptName(to)}`);
    M = derive(); select("appeal", nextAppeal(null));
  }

  // выбор получателей (список слева, переписка): перерисовать, не сбрасывая прокрутку
  function keepScroll() {
    const y = $("#chatbox")?.scrollTop, ly = $("#list").scrollTop;
    renderList(); $("#list").scrollTop = ly;
    renderRcpt();
    if (mode === "group") { renderChat(); if (y != null) $("#chatbox").scrollTop = y; }
  }
  document.addEventListener("click", (e) => {
    const t = e.target;
    const tb = t.closest("[data-tab]"); if (tb) { tab = tb.dataset.tab; const { todo, done } = deptAppeals(); return select("appeal", (tab === "todo" ? todo : done)[0]?.id || null); }
    const vw = t.closest("[data-view]"); if (vw) { view = vw.dataset.view; localStorage.setItem("unipulse.op.view", view); if (tab !== "todo") { tab = "todo"; } renderList(); document.querySelector('.it[aria-current="true"], .gh2[aria-current="true"]')?.scrollIntoView({ block: "nearest" }); return; }
    const mo = t.closest("[data-more]"); if (mo) { openGroups.add(mo.dataset.more); return renderList(); }
    const gr = t.closest("[data-group]");
    if (gr) {
      if (mode === "group" && cur === gr.dataset.group) { // группа уже открыта: заголовок выбирает всех / снимает
        const open = M.members(M.gById.get(cur)).filter((id) => !isDone(id));
        rcpt = open.every((id) => rcpt.has(id)) ? new Set() : new Set(open);
        return keepScroll();
      }
      return selectGroup(gr.dataset.group);
    }
    const ex = t.closest("[data-exclude]");
    if (ex) { post({ type: "exclude", target: cur, appeal_ids: [ex.dataset.exclude] }).then(() => { rcpt.delete(ex.dataset.exclude); toast("Убрано из группы — станет отдельным обращением"); render(); }); return; }
    const ap = t.closest("[data-appeal]"); if (ap) return selectAppeal(ap.dataset.appeal);
    const rc = t.closest("[data-rc]");
    // выбор получателей в группе: клик по сообщению — один студент, по названию группы — все / никого; прокрутку не сбрасываем
    if (rc) { const id = rc.dataset.rc; rcpt.has(id) ? rcpt.delete(id) : rcpt.add(id); return keepScroll(); }
    if (t.closest("#rc-all")) {
      const c = candidates();
      rcpt = c.every((id) => rcpt.has(id)) ? new Set(mode === "appeal" ? [cur] : []) : new Set(c);
      return keepScroll();
    }
    if (t.closest("#insert")) { const d = modelDraft(), ta = $("#edit"); if (ansOpen) { ansOpen = false; renderAnswer(); } ta.value = d.text; edits[key()] = d.text; grow(ta); ta.focus(); ta.setSelectionRange(0, 0); ta.scrollTop = 0; return; }
    if (t.closest("#ans-toggle")) { ansOpen = !ansOpen; return renderAnswer(); }
    if (t.closest("#notours")) { reassignOpen = true; renderChat(); $("#to")?.focus(); return; }
    if (t.closest("#cancel")) { reassignOpen = false; return renderChat(); }
    if (t.closest("#move")) return reassign($("#to").value);
  });
  // подсветка: навёл на сноску — подсвечена карточка, и наоборот
  const hl = (n, on) => document.querySelectorAll(`#ans [data-s="${n}"]`).forEach((x) => x.classList.toggle("hl", on));
  document.addEventListener("mouseover", (e) => { const x = e.target.closest?.("#ans [data-s]"); if (x) hl(x.dataset.s, true); });
  document.addEventListener("mouseout", (e) => { const x = e.target.closest?.("#ans [data-s]"); if (x) hl(x.dataset.s, false); });
  $("#compose").addEventListener("submit", (e) => { e.preventDefault(); sendDraft(); });
  document.addEventListener("input", (e) => {
    if (e.target.id === "edit") { edits[key()] = e.target.value; grow(e.target); }
  });
  $("#dept").addEventListener("change", (e) => { dept = e.target.value; tab = "todo"; M = derive(); select("appeal", deptAppeals().todo[0]?.id || null); });
  document.addEventListener("keydown", (e) => {
    if (e.target.id === "edit" && e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); return sendDraft(); }
    if (/TEXTAREA|INPUT|SELECT/.test(e.target.tagName) || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "j" || e.key === "о" || e.key === "k" || e.key === "л") {
      e.preventDefault();
      const ids = [...document.querySelectorAll(".it[data-appeal]")].map((x) => x.dataset.appeal);
      const i = ids.indexOf(cur), d = e.key === "j" || e.key === "о" ? 1 : -1;
      const nx = ids[Math.max(0, Math.min(ids.length - 1, i + d))]; if (nx) selectAppeal(nx);
    }
  });

  /* свежие данные: новое обращение из формы студента появляется само */
  async function poll() {
    if (!live) return;
    try {
      const h = await getJSON("/api/health");
      if (h.version !== version) {
        D = await getJSON("/api/data"); version = D.data_version; actions = (await getJSON("/api/actions")).actions || [];
        const busy = document.activeElement && document.activeElement.id === "edit";
        M = derive();
        if (busy) { renderDepts(); renderList(); } else render();
      }
    } catch (_) {}
  }

  (async () => {
    await load();
    if (!D || !D.groups) {
      $("#chat").innerHTML = `<div class="blank"><b>Нет данных</b>Сервер не отвечает, и файл <code>web/data/demo.js</code> не найден. Запустите <code>.venv/bin/python -m unipulse.server</code> и обновите страницу.</div>`;
      return;
    }
    M = derive();
    const want = decodeURIComponent(location.hash.slice(1));
    const a0 = want && M.byId.get(want), g0 = want && M.gById.get(want);
    if (a0) { dept = M.ownerA(a0); mode = "appeal"; cur = a0.id; }
    else if (g0) {
      dept = M.ownerG(g0);
      if (M.members(g0).length > 1) { mode = "group"; cur = g0.gid; view = "groups"; } else { mode = "appeal"; cur = g0.appeal_ids[0]; }
    } else { dept = "IT"; cur = deptAppeals().todo[0]?.id || null; }
    select(mode, cur);
    // ссылка на другое обращение в той же вкладке (#A-0015)
    window.addEventListener("hashchange", () => {
      const id = decodeURIComponent(location.hash.slice(1)), a = M.byId.get(id), g = M.gById.get(id);
      if (a && id !== cur) { dept = M.ownerA(a); select("appeal", id); }
      else if (g && id !== cur) { dept = M.ownerG(g); selectGroup(id); }
    });
    setInterval(poll, 4000);
  })();
})();
