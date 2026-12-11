/* Рабочее место отдела UniPulse (макет «Отдел v2», 11.12).
   Слева — обращения отдела по одному и плашка групп; в центре — переписка со студентом (или вся группа);
   справа — готовый ответ (шаблон или модель) с регламентом, пунктом положения и прецедентом.
   Система сама ничего не отправляет: ответ уходит только по кнопке оператора и пишется в журнал /api/actions
   (reply — одному студенту, approve — всей группе; exclude, reassign — как раньше). */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const masked = (s) => esc(s).replace(/&lt;([А-ЯЁA-Z]+)&gt;/g, '<span class="mask">$1</span>');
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
  let editing = false, showCtx = false, allGroups = false, reassignOpen = false, compose = "";
  const edits = {};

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
    const rank = (a) => (a.id.startsWith("NEW-") ? 2 : 0) + (M.repeatOf(a) ? 1 : 0);
    const todo = all.filter((a) => !isDone(a.id)).sort((a, b) => rank(b) - rank(a) || (b.date > a.date ? 1 : -1));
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
  function renderList() {
    const { todo, done } = deptAppeals();
    $("#n-todo").textContent = todo.length; $("#n-done").textContent = done.length;
    document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tab === tab)));
    let html = "";
    if (tab === "todo") {
      const gs = deptGroups(), shown = allGroups ? gs : gs.slice(0, 3);
      if (gs.length) html += `<div class="groups"><div class="gh"><b>Группы</b><span>один ответ всем сразу</span></div>
        ${shown.map(({ g, open }) => {
          const place = short((g.places || []).filter((p) => p && p !== "место не указано").slice(-1)[0] || "место не указано");
          return `<button class="grow ${g.repeat_of ? "rep" : ""}" data-group="${esc(g.gid)}" aria-current="${mode === "group" && cur === g.gid}">
            <span class="cnt">${open.length}</span><span class="tx"><b>${esc(what(g.title))}</b><span>${esc(place)}${g.repeat_of ? " · повтор" : ""}</span></span></button>`;
        }).join("")}
        ${gs.length > 3 ? `<button class="all" id="all-groups">${allGroups ? "Свернуть" : `Все группы · ${gs.length}`}</button>` : ""}</div>`;
      html += `<div class="list-cap">Обращения · ${todo.length}</div>`;
    }
    const items = tab === "todo" ? todo : done;
    html += items.length ? `<div class="items">${items.map((a) => {
      const g = M.groupOf(a);
      const dot = tab === "done" ? "done" : a.id.startsWith("NEW-") ? "new" : M.repeatOf(a) ? "hot" : "";
      const meta = tab === "done"
        ? `отвечено ${sentAt(M.answered[a.id].slice(-1)[0].at)} · ${a.id}`
        : `${a.id} · ${short(a.location?.label && a.location.label !== "место не указано" ? a.location.label : "место не указано")} · ${when(a.date)}${g ? ` · в группе ${M.members(g).length}` : ""}`;
      return `<button class="it" data-appeal="${esc(a.id)}" aria-current="${mode === "appeal" && cur === a.id}"><span class="dot ${dot}"></span>
        <span class="tx"><b>${esc(plainMasked(a.text))}</b><span>${esc(meta)}</span></span></button>`;
    }).join("")}</div>` : `<div class="empty-list">${tab === "todo" ? "Все обращения отдела отвечены. Новые появятся здесь сами." : "Пока никому не ответили."}</div>`;
    $("#list").innerHTML = html;
  }

  /* ── центр ── */
  function basisOf(g) {
    if (!g) return "";
    const out = [];
    (g.kb || []).filter((k) => k.cited).forEach((k) => out.push(`<details><summary><span class="id">п. ${esc(k.num)}</span><b>${esc(k.title)}</b></summary><p>${esc(k.text)}</p></details>`));
    if (g.regulation) out.push(`<details><summary><span class="id">${esc(g.regulation.id)}</span><b>${esc(g.regulation.title)}</b> · ${esc(g.regulation.sla)}</summary><p>${esc(g.regulation.text)}</p></details>`);
    if (g.precedent) out.push(`<details><summary><span class="id">${esc(g.precedent.id)}</span><b>${esc(g.precedent.title)}</b> · решён за ${esc(g.precedent.days)} дн.</summary><p>${esc(g.precedent.location ? g.precedent.location + ": " : "")}${esc(g.precedent.resolution)} (закрыт ${esc(g.precedent.closed)})</p></details>`);
    return out.length ? `<div class="basis"><h4>На чём основан ответ</h4>${out.join("")}</div>` : "";
  }
  const deptName = (id) => D.departments.find((d) => d.id === id)?.name || id;
  function reassignHTML() {
    return reassignOpen
      ? `<span class="reassign"><select id="to" aria-label="Передать в отдел">${D.departments.filter((d) => d.id !== dept).map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("")}</select><button class="chip-btn dark" id="move">Передать</button><button class="chip-btn" id="cancel">Отмена</button></span>`
      : `<button class="chip-btn" id="notours">Не наш отдел</button>`;
  }
  function replyBubbles(list, label) {
    return (list || []).map((r) => `<div class="msg me ${r.group ? "group" : ""}"><span class="who">Вы · ${esc(sentAt(r.at))}${r.group && label ? ` · ${label}` : ""}</span><span class="bub">${esc(r.text)}</span></div>`).join("");
  }

  function renderChat() {
    const el = $("#chat");
    if (mode === "group") return renderGroupChat(el);
    const a = cur && M.byId.get(cur);
    if (!a) { el.innerHTML = `<div class="blank"><b>Выберите обращение</b>Слева — обращения отдела по одному. Группы похожих обращений — в плашке сверху: им можно ответить сразу всем.</div>`; return; }
    const g = M.groupOf(a), others = g ? M.members(g).filter((id) => id !== a.id) : [];
    const openOthers = others.filter((id) => !isDone(id));
    const place = a.location?.label || "место не указано";
    const r = a.route || {}, rp = M.repeatOf(a);
    const prob = !g && a.problem_id ? M.pById.get(a.problem_id) : null;
    el.innerHTML = `
      <div class="chat-h"><div class="tt"><b>${esc(g ? what(g.title) : plainMasked(a.text).slice(0, 70) + (a.text.length > 70 ? "…" : ""))}</b>
        <span class="${rp && !isDone(a.id) ? "hot" : ""}">${rp ? "Повтор · " : ""}${esc(INTENT[a.intent] || "")} · ${esc(place)} · ${esc(when(a.date))}</span></div>
        <div class="acts">${isDone(a.id) ? "" : reassignHTML()}</div></div>
      <div class="chat" id="chatbox">
        ${g ? `<div class="ctx"><div class="row"><span>${others.length === 1 ? "Ещё 1 студент пишет" : `Ещё ${students(others.length)} пишут`} о том же <span class="hint">· группа ${esc(g.gid)}</span></span>
            <span style="display:flex;gap:10px;align-items:center"><button class="tog" id="tog">${showCtx ? "Скрыть" : "Показать"}</button>${openOthers.length ? `<button class="chip-btn dark" data-group="${esc(g.gid)}">Ответить всем ${openOthers.length + (isDone(a.id) ? 0 : 1)}</button>` : ""}</span></div>
          ${showCtx ? `<div class="body">${others.map((id) => { const o = M.byId.get(id); return `<div class="q"><span class="id">${esc(id)}</span><span>${masked(o.text)}${isDone(id) ? ' <span class="muted">· отвечено</span>' : ""}</span></div>`; }).join("")}</div>` : ""}</div>` : ""}
        ${prob ? `<div class="ctx"><div class="row"><span>Относится к известной проблеме «${esc(what(prob.label || prob.title))}» <span class="hint">· ${esc(prob.problem_id)}, ${prob.size} ${plural(prob.size, "обращение", "обращения", "обращений")}</span></span><a class="chip-btn" href="../pulse/#p=30&open=${encodeURIComponent(prob.problem_id)}">Карточка проблемы</a></div></div>` : ""}
        ${rp ? `<div class="ctx rep"><div class="row"><span><b>Повтор после починки.</b> ${esc(rp.reason)}</span></div></div>` : ""}
        <div class="msg ${a.id.startsWith("NEW-") ? "new" : ""}"><span class="who">Студент · ${esc(when(a.date))} · <span class="id">${esc(a.id)}</span></span><span class="bub">${masked(a.text)}</span></div>
        <span class="sys">Система: ${esc(INTENT[a.intent] || "")} → ${esc(deptName(r.department_id || "UNKNOWN"))}${r.confidence != null ? ` (${Math.round(r.confidence * 100)}%)` : ""} · ${esc(place)}. Персональные данные скрыты.</span>
        ${replyBubbles(M.answered[a.id], "ответ всей группе")}
      </div>
      <div class="compose"><div class="box"><textarea id="compose" rows="1" placeholder="Написать студенту своими словами">${esc(compose)}</textarea><button class="send ${compose.trim() ? "on" : ""}" id="send-own" aria-label="Отправить">↑</button></div>
        <div class="note">Enter — отправить, Shift+Enter — новая строка. Готовый ответ — справа.</div></div>`;
    const box = $("#chatbox"); box.scrollTop = box.scrollHeight;
  }

  function renderGroupChat(el) {
    const g = M.gById.get(cur);
    if (!g) { mode = "appeal"; cur = null; return renderChat(); }
    const ids = M.members(g).sort((x, y) => (M.byId.get(x).date > M.byId.get(y).date ? 1 : -1));
    const places = [...new Set(ids.map((id) => M.byId.get(id).location?.label).filter((x) => x && x !== "место не указано"))];
    const dates = ids.map((id) => M.byId.get(id).date).sort();
    const groupReplies = [];
    ids.forEach((id) => (M.answered[id] || []).filter((r) => r.group === g.gid).forEach((r) => { if (!groupReplies.some((x) => x.at === r.at)) groupReplies.push(r); }));
    el.innerHTML = `
      <div class="chat-h"><div class="tt"><b>${esc(what(g.title))}</b>
        <span class="${g.repeat_of ? "hot" : ""}">${g.repeat_of ? "Повтор · " : ""}${students(ids.length)} · ${esc(places.slice(0, 3).join(", ") || "место не указано")} · ${esc(when(dates[0]))}${dates.length > 1 ? ` — ${esc(when(dates[dates.length - 1]))}` : ""}</span></div>
        <div class="acts">${ids.some((id) => !isDone(id)) ? reassignHTML() : ""}</div></div>
      <div class="chat" id="chatbox">
        ${(g.why_merged || []).length ? `<div class="ctx"><div class="row"><span>Почему система считает их одной группой</span><button class="tog" id="tog">${showCtx ? "Скрыть" : "Показать"}</button></div>
          ${showCtx ? `<div class="body"><ul>${g.why_merged.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}</div>` : ""}
        ${g.repeat_of ? `<div class="ctx rep"><div class="row"><span><b>Повтор после починки.</b> ${esc(g.repeat_of.reason)}</span></div></div>` : ""}
        ${ids.map((id) => { const a = M.byId.get(id); return `<div class="msg ${id.startsWith("NEW-") ? "new" : ""}"><span class="who"><span class="id">${esc(id)}</span> · ${esc(when(a.date))}${a.location?.label && a.location.label !== "место не указано" ? ` · ${esc(short(a.location.label))}` : ""}
          ${isDone(id) ? '<span class="ok">✓ отвечено</span>' : ids.length > 2 ? `<button class="x" data-exclude="${esc(id)}">убрать из группы</button>` : ""}<button class="x" data-appeal="${esc(id)}">открыть</button></span>
          <span class="bub">${masked(a.text)}</span></div>`; }).join("")}
        <span class="sys">Общий ответ готовится один раз — справа. Если чьё-то обращение не про это, уберите его из группы: оно станет отдельным.</span>
        ${replyBubbles(groupReplies.map((r) => Object.assign({}, r, { group: g.gid })), "всей группе")}
      </div>`;
    const box = $("#chatbox"); box.scrollTop = box.scrollHeight;
  }

  /* ── справа: ответ ── */
  function renderAnswer() {
    const el = $("#ans");
    const fine = `<p class="fine">Система сама ничего не отправляет: ответ уходит, только когда вы нажмёте «Отправить».</p>`;
    if (mode === "group") {
      const g = M.gById.get(cur); if (!g) { el.innerHTML = ""; return; }
      const ids = M.members(g), open = ids.filter((id) => !isDone(id));
      const key = "G:" + g.gid, text = edits[key] ?? g.draft ?? "";
      if (!open.length) {
        el.innerHTML = `<div class="ans-h"><b>Ответ</b><span class="st sent"><i></i>отправлен</span></div><div class="ans-body"><p class="sent-note">✓ Все ${students(ids.length)} группы получили ответ.</p></div>${fine}`;
        return;
      }
      el.innerHTML = `<div class="ans-h"><b>Ответ всем</b><span class="st"><i></i>${g.draft_source === "llm" ? "черновик модели" : "черновик по шаблону"}</span></div>
        <div class="ans-body">
          <span class="who-for">Получат <b>${toStudents(open.length)}</b>${open.length < ids.length ? ` · ${ids.length - open.length} уже отвечено` : ""}</span>
          ${editing ? `<textarea class="ans-edit" id="edit">${esc(text)}</textarea>` : `<div class="ans-text">${esc(text)}</div>`}
          ${g.operator_note || (g.checklist || []).length ? `<div class="ans-note">${esc(g.operator_note || "")}${(g.checklist || []).length ? `<ul>${g.checklist.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>` : ""}
          ${basisOf(g)}
        </div>
        <div class="ans-acts"><button class="btn-o" id="edit-toggle">${editing ? "Готово" : "Изменить"}</button><button class="btn-main" id="send-draft">Отправить всем ${open.length} <kbd>⌘↵</kbd></button></div>${fine}`;
      return;
    }
    const a = cur && M.byId.get(cur);
    if (!a) { el.innerHTML = `<div class="ans-h"><b>Ответ</b><span class="st none"><i></i>нет обращения</span></div><div class="blank" style="padding:0">Выберите обращение — здесь появится готовый ответ с источниками.</div>`; return; }
    const g = M.gById.get(a.gid), grp = M.groupOf(a);
    const done = M.answered[a.id];
    if (done && !editing) {
      el.innerHTML = `<div class="ans-h"><b>Ответ</b><span class="st sent"><i></i>отправлен</span></div>
        <div class="ans-body"><div class="ans-text">${esc(done.slice(-1)[0].text)}</div><p class="sent-note">✓ Отправлено ${esc(sentAt(done.slice(-1)[0].at))}${done.slice(-1)[0].group ? " · вместе с группой" : ""}</p>${basisOf(g)}</div>${fine}`;
      return;
    }
    const key = "A:" + a.id, text = edits[key] ?? a.draft?.text ?? "";
    const openOthers = grp ? M.members(grp).filter((id) => id !== a.id && !isDone(id)) : [];
    const src = a.draft?.source === "llm" ? "черновик модели" : "черновик по шаблону";
    const note = a.draft?.operator_note || g?.operator_note || "";
    const checklist = a.draft?.checklist?.length ? a.draft.checklist : g?.checklist || [];
    el.innerHTML = `<div class="ans-h"><b>Ответ</b><span class="st"><i></i>${src}</span></div>
      <div class="ans-body">
        <span class="who-for">Студенту <b class="id">${esc(a.id)}</b></span>
        ${openOthers.length ? `<button class="also" data-group="${esc(grp.gid)}"><span>Такой же ответ ждут ещё ${toStudents(openOthers.length).replace("студенту", "студент").replace("студентам", plural(openOthers.length, "студент", "студента", "студентов"))}</span><b>Ответить всем →</b></button>` : ""}
        ${editing ? `<textarea class="ans-edit" id="edit">${esc(text)}</textarea>` : `<div class="ans-text">${esc(text)}</div>`}
        ${note || checklist.length ? `<div class="ans-note">${esc(note)}${checklist.length ? `<ul>${checklist.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>` : ""}
        ${basisOf(g)}
      </div>
      <div class="ans-acts"><button class="btn-o" id="edit-toggle">${editing ? "Готово" : "Изменить"}</button><button class="btn-main" id="send-draft">Отправить студенту <kbd>⌘↵</kbd></button></div>${fine}`;
  }

  function sideStatus() {
    const s = $("#src");
    s.className = "src" + (live ? " on" : "");
    s.lastElementChild.textContent = live ? "данные сервера" : "демо-файл: действия не сохраняются";
  }
  function render() { M = derive(); renderDepts(); renderList(); renderChat(); renderAnswer(); sideStatus(); }

  /* ── действия ── */
  function selectAppeal(id) { mode = "appeal"; cur = id; editing = false; showCtx = false; reassignOpen = false; compose = ""; history.replaceState(null, "", "#" + encodeURIComponent(id)); render(); document.querySelector(`[data-appeal="${CSS.escape(id)}"].it`)?.scrollIntoView({ block: "nearest" }); }
  function selectGroup(gid) { mode = "group"; cur = gid; editing = false; showCtx = false; reassignOpen = false; tab = "todo"; history.replaceState(null, "", "#" + encodeURIComponent(gid)); render(); }
  function nextAppeal(skip) {
    const { todo } = deptAppeals();
    return todo.find((a) => a.id !== skip)?.id || null;
  }
  async function sendDraft() {
    const ta = $("#edit"); if (ta) edits[(mode === "group" ? "G:" : "A:") + cur] = ta.value;
    if (mode === "group") {
      const g = M.gById.get(cur); if (!g) return;
      const open = M.members(g).filter((id) => !isDone(id)); if (!open.length) return;
      const text = (edits["G:" + g.gid] ?? g.draft ?? "").trim(); if (!text) return toast("Пустой ответ не отправить");
      await post({ type: "approve", target: g.gid, appeal_ids: open, text, department_id: dept });
      delete edits["G:" + g.gid]; editing = false;
      toast(`Отправлено ${toStudents(open.length)}`);
      render();
      return;
    }
    const a = M.byId.get(cur); if (!a || isDone(a.id)) return;
    const text = (edits["A:" + a.id] ?? a.draft?.text ?? "").trim(); if (!text) return toast("Пустой ответ не отправить");
    await post({ type: "reply", target: a.id, appeal_ids: [a.id], text, department_id: dept });
    delete edits["A:" + a.id]; editing = false;
    toast("Ответ отправлен студенту");
    M = derive();
    const nx = nextAppeal(a.id);
    nx ? selectAppeal(nx) : render();
  }
  async function sendOwn() {
    const text = compose.trim(); if (!text || mode !== "appeal") return;
    await post({ type: "reply", target: cur, appeal_ids: [cur], text, department_id: dept, own: true });
    compose = ""; toast("Сообщение отправлено"); render();
  }
  async function reassign(to) {
    const ids = mode === "group" ? M.members(M.gById.get(cur)) : [cur];
    await post({ type: "reassign", target: cur, appeal_ids: ids, from: dept, to });
    toast(`Передано: ${deptName(to)}`);
    mode = "appeal"; cur = null; reassignOpen = false; M = derive();
    cur = nextAppeal(null); render();
  }

  document.addEventListener("click", (e) => {
    const t = e.target;
    const tb = t.closest("[data-tab]"); if (tb) { tab = tb.dataset.tab; const { todo, done } = deptAppeals(); mode = "appeal"; cur = (tab === "todo" ? todo : done)[0]?.id || null; editing = false; return render(); }
    const gr = t.closest("[data-group]"); if (gr) return selectGroup(gr.dataset.group);
    const ex = t.closest("[data-exclude]");
    if (ex) { post({ type: "exclude", target: cur, appeal_ids: [ex.dataset.exclude] }).then(() => { toast(`${ex.dataset.exclude} убрано из группы — станет отдельным обращением`); render(); }); return; }
    const ap = t.closest("[data-appeal]"); if (ap) return selectAppeal(ap.dataset.appeal);
    if (t.closest("#all-groups")) { allGroups = !allGroups; return renderList(); }
    if (t.closest("#tog")) { showCtx = !showCtx; return renderChat(); }
    if (t.closest("#edit-toggle")) { const ta = $("#edit"); if (ta) edits[(mode === "group" ? "G:" : "A:") + cur] = ta.value; editing = !editing; renderAnswer(); if (editing) { const n = $("#edit"); n.focus(); n.setSelectionRange(n.value.length, n.value.length); } return; }
    if (t.closest("#send-draft")) return sendDraft();
    if (t.closest("#send-own")) return sendOwn();
    if (t.closest("#notours")) { reassignOpen = true; renderChat(); $("#to")?.focus(); return; }
    if (t.closest("#cancel")) { reassignOpen = false; return renderChat(); }
    if (t.closest("#move")) return reassign($("#to").value);
  });
  document.addEventListener("input", (e) => {
    if (e.target.id === "compose") { compose = e.target.value; e.target.nextElementSibling.classList.toggle("on", !!compose.trim()); e.target.style.height = "auto"; e.target.style.height = Math.min(140, e.target.scrollHeight) + "px"; }
    if (e.target.id === "edit") edits[(mode === "group" ? "G:" : "A:") + cur] = e.target.value;
  });
  $("#dept").addEventListener("change", (e) => { dept = e.target.value; tab = "todo"; mode = "appeal"; M = derive(); cur = deptAppeals().todo[0]?.id || null; editing = false; render(); });
  document.addEventListener("keydown", (e) => {
    if (e.target.id === "compose" && e.key === "Enter" && !e.shiftKey && !e.metaKey && !e.ctrlKey) { e.preventDefault(); return sendOwn(); }
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); return sendDraft(); }
    if (e.key === "Escape" && editing) { editing = false; return renderAnswer(); }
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
        const busy = document.activeElement && /compose|edit/.test(document.activeElement.id);
        if (busy) { M = derive(); renderDepts(); renderList(); } else render();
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
      if (M.members(g0).length > 1) { mode = "group"; cur = g0.gid; } else { mode = "appeal"; cur = g0.appeal_ids[0]; }
    } else { dept = "IT"; cur = deptAppeals().todo[0]?.id || null; }
    render();
    setInterval(poll, 4000);
  })();
})();
