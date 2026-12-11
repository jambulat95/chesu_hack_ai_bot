/* Рабочее место отдела UniPulse (11.12, третий проход — привычный чат).
   Слева — очередь: группы похожих обращений деревом (заголовок группы, под ним студенты), ниже — отдельные.
   В центре — переписка и поле ввода внизу; над полем «Кому»: этот студент и похожие из группы, можно отметить нужных.
   Справа — готовый ответ модели (или шаблон) с основанием и кнопкой «Вставить в ответ».
   Система сама ничего не отправляет: ответ уходит только по кнопке оператора и пишется в журнал /api/actions
   (reply — одному студенту, approve — нескольким из группы; exclude, reassign — как раньше). */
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
  let reassignOpen = false;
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
  function itemHTML(a, meta, cls) {
    return `<button class="it ${cls || ""}" data-appeal="${esc(a.id)}" aria-current="${mode === "appeal" && cur === a.id}">
      <span class="tx"><b>${esc(plainMasked(a.text))}</b><span>${esc(meta)}</span></span></button>`;
  }
  function renderList() {
    const { todo, done } = deptAppeals();
    $("#n-todo").textContent = todo.length; $("#n-done").textContent = done.length;
    document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tab === tab)));
    let html = "";
    if (tab === "todo") {
      const gs = deptGroups(), inGroup = new Set();
      gs.forEach(({ open }) => open.forEach((id) => inGroup.add(id)));
      if (gs.length) {
        html += `<div class="sec">Похожие обращения — можно ответить всем сразу</div>`;
        html += gs.map(({ g, open }) => {
          const list = open.map((id) => M.byId.get(id)).sort((x, y) => (y.id.startsWith("NEW-") - x.id.startsWith("NEW-")) || (y.date > x.date ? 1 : -1));
          const full = openGroups.has(g.gid) || list.length <= 4 || list.some((a) => mode === "appeal" && a.id === cur && list.indexOf(a) >= 3);
          const shown = full ? list : list.slice(0, 3);
          const on = (mode === "group" && cur === g.gid) || (mode === "appeal" && open.includes(cur));
          return `<div class="grp ${on ? "on" : ""}">
            <button class="gh2" data-group="${esc(g.gid)}" aria-current="${mode === "group" && cur === g.gid}" title="Открыть всю группу">
              <span class="cnt">${open.length}</span><span class="tx"><b>${esc(groupTitle(g))}</b><span>${esc(students(open.length))} пишут об одном</span></span></button>
            <div class="mem">${shown.map((a) => itemHTML(a, when(a.date), a.id.startsWith("NEW-") ? "fresh" : "")).join("")}
              ${list.length > shown.length ? `<button class="more" data-more="${esc(g.gid)}">ещё ${list.length - shown.length}</button>` : ""}</div>
          </div>`;
        }).join("");
      }
      const singles = todo.filter((a) => !inGroup.has(a.id));
      if (singles.length) {
        if (gs.length) html += `<div class="sec">Отдельные обращения</div>`;
        html += singles.map((a) => itemHTML(a, [placeOf(a), when(a.date)].filter(Boolean).join(" · "), a.id.startsWith("NEW-") ? "fresh" : "")).join("");
      }
      if (!todo.length) html = `<div class="empty-list">Все обращения отвечены. Новые появятся здесь сами.</div>`;
    } else {
      html = done.length ? done.map((a) => itemHTML(a, `отвечено ${sentAt(M.answered[a.id].slice(-1)[0].at)}`)).join("")
        : `<div class="empty-list">Пока никому не ответили.</div>`;
    }
    $("#list").innerHTML = html;
  }

  /* ── центр: только чтение ── */
  function basisOf(g) {
    if (!g) return "";
    const out = [];
    (g.kb || []).filter((k) => k.cited).forEach((k) => out.push(`<li><b>п. ${esc(k.num)} ${esc(k.title)}</b>${k.doc ? `<span>${esc(k.doc)}</span>` : ""}</li>`));
    if (g.regulation) out.push(`<li><b>${esc(g.regulation.title)} — ${esc(g.regulation.sla)}</b><span>${esc(g.regulation.text)}</span></li>`);
    if (g.precedent) out.push(`<li><b>Похожий случай: ${esc(g.precedent.title)}</b><span>${esc(g.precedent.location ? g.precedent.location + ": " : "")}${esc(g.precedent.resolution)}, решён за ${esc(g.precedent.days)} дн.</span></li>`);
    return out.length ? `<details class="basis"><summary>На чём основан ответ</summary><ul>${out.join("")}</ul></details>` : "";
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
  function stepsHTML(a) {
    const S = (a.steps || []).filter((x) => x.step !== "Черновик ответа");
    if (!S.length) return "";
    return `<details class="basis steps" open><summary>Как система разобрала обращение</summary><ul>${S.map((x) =>
      `<li><b>${esc(x.step)}</b><span>${masked(x.text)}</span>${x.detail && x.step !== "Связь" ? `<span class="det">${masked(x.detail)}</span>` : ""}</li>`).join("")}</ul></details>`;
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
      <div class="chat-h"><b>${esc(KIND[a.intent] || "Обращение")}${pl ? ` — ${esc(pl)}` : ""}</b></div>
      <div class="chat" id="chatbox">
        <div class="msg"><span class="who">Студент · ${esc(when(a.date))}</span><span class="bub">${masked(a.text)}</span></div>
        ${stepsHTML(a)}
        ${repeatLine(M.repeatOf(a))}
        ${replyBubbles((M.answered[a.id] || []).map((r) => Object.assign({}, r, { n: r.n })))}
      </div>`;
    const box = $("#chatbox"); box.scrollTop = box.scrollHeight;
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
      <div class="chat-h"><b>${esc(groupTitle(g))}</b><span>${esc(students(ids.length))} · ${esc(whyText)}</span></div>
      <div class="chat" id="chatbox">
        ${ids.map((id) => { const a = M.byId.get(id); return `<div class="msg ${rcpt.has(id) ? "" : "off"}"><span class="who"><button type="button" class="chip mini" data-rc="${esc(id)}" aria-pressed="${rcpt.has(id)}"><span>${rcpt.has(id) ? "получит ответ" : "не получит"}</span></button>Студент · ${esc(when(a.date))}${isDone(id) ? " · уже отвечено" : ""}
          ${!isDone(id) && ids.length > 2 ? `<button class="lnk x" data-exclude="${esc(id)}">убрать из группы</button>` : ""}</span>
          <span class="bub">${masked(a.text)}</span></div>`; }).join("")}
        ${repeatLine(g.repeat_of)}
        ${replyBubbles(replies)}
      </div>`;
    const box = $("#chatbox"); box.scrollTop = box.scrollHeight;
  }

  /* поле ввода и «Кому» */
  function renderRcpt() {
    const el = $("#rcpt"), c = candidates();
    $("#compose").hidden = !c.length;
    if (!c.length) { el.innerHTML = ""; return; }
    const chip = (attr, label, on, fixed) => `<button type="button" class="chip ${fixed ? "fixed" : ""}" ${attr} aria-pressed="${on}"><span>${esc(label)}</span></button>`;
    if (mode === "group") {
      const n = c.filter((id) => rcpt.has(id)).length, all = n === c.length;
      el.innerHTML = `<span class="lbl">Кому: ${n ? `${n} из ${students(c.length)}` : "никого не выбрали"} — отметьте галочкой в переписке</span>
        <button type="button" class="lnk" id="rc-all">${all ? "снять всех" : "выбрать всех"}</button>`;
      return;
    }
    const others = c.filter((id) => id !== cur), withOthers = others.length && others.every((id) => rcpt.has(id));
    el.innerHTML = `<span class="lbl">Кому:</span>${chip("", "этому студенту", true, true)}
      ${others.length ? chip('id="rc-all"', `ещё ${toStudents(others.length)} с той же проблемой`, withOthers) +
        `<button type="button" class="lnk" data-group="${esc(M.groupOf(M.byId.get(cur)).gid)}">выбрать по одному</button>` : ""}`;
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
    if (mode === "group") { const g = M.gById.get(cur); return g && { text: g.draft || "", src: g.draft_source, note: g.operator_note || "", checklist: g.checklist || [], g }; }
    const a = cur && M.byId.get(cur); if (!a) return null;
    const g = M.gById.get(a.gid);
    return { text: a.draft?.text || "", src: a.draft?.source, note: a.draft?.operator_note || g?.operator_note || "",
      checklist: a.draft?.checklist?.length ? a.draft.checklist : g?.checklist || [], g };
  }
  function renderAnswer() {
    const el = $("#ans"), d = modelDraft();
    if (!d) { el.innerHTML = `<div class="ans-h"><b>Ответ модели</b></div>`; return; }
    const note = noteText(d.note);
    el.innerHTML = `<div class="ans-h"><b>Ответ модели</b><span>${d.src === "llm" ? "Написан моделью по регламенту и положениям" : "Собран по регламенту и положениям"} — проверьте перед отправкой</span></div>
      <div class="ans-body">
        ${d.text ? `<div class="ans-text">${esc(d.text)}</div><button class="btn-o wide" id="insert">Вставить в ответ</button>` : `<p class="ans-note">Модель не подготовила ответ — напишите сами.</p>`}
        ${note || d.checklist.length ? `<div class="ans-note">${esc(note)}${d.checklist.length ? `<ul>${d.checklist.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>` : ""}
        ${basisOf(d.g)}
      </div>
      <div class="ans-foot">${reassignHTML()}</div>`;
  }

  function sideStatus() {
    const s = $("#src");
    s.hidden = live;
    s.lastElementChild.textContent = "демо-файл: ответы не сохраняются";
  }
  function render() { M = derive(); renderDepts(); renderList(); renderChat(); renderRcpt(); syncCompose(); renderAnswer(); sideStatus(); }

  /* ── действия ── */
  function select(m, id) {
    mode = m; cur = id; reassignOpen = false; M = derive(); rcpt = defaultRcpt();
    if (id) history.replaceState(null, "", "#" + encodeURIComponent(id));
    render();
    if (m === "appeal") document.querySelector(`.it[data-appeal="${CSS.escape(id || "")}"][aria-current="true"]`)?.scrollIntoView({ block: "nearest" });
  }
  const selectAppeal = (id) => select("appeal", id);
  const selectGroup = (gid) => { tab = "todo"; select("group", gid); };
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

  document.addEventListener("click", (e) => {
    const t = e.target;
    const tb = t.closest("[data-tab]"); if (tb) { tab = tb.dataset.tab; const { todo, done } = deptAppeals(); return select("appeal", (tab === "todo" ? todo : done)[0]?.id || null); }
    const mo = t.closest("[data-more]"); if (mo) { openGroups.add(mo.dataset.more); return renderList(); }
    const gr = t.closest("[data-group]"); if (gr) return selectGroup(gr.dataset.group);
    const ex = t.closest("[data-exclude]");
    if (ex) { post({ type: "exclude", target: cur, appeal_ids: [ex.dataset.exclude] }).then(() => { rcpt.delete(ex.dataset.exclude); toast("Убрано из группы — станет отдельным обращением"); render(); }); return; }
    const ap = t.closest("[data-appeal]"); if (ap) return selectAppeal(ap.dataset.appeal);
    const rc = t.closest("[data-rc]");
    if (rc) { const id = rc.dataset.rc; rcpt.has(id) ? rcpt.delete(id) : rcpt.add(id); renderRcpt(); if (mode === "group") renderChat(); return; }
    if (t.closest("#rc-all")) {
      const c = candidates();
      rcpt = c.every((id) => rcpt.has(id)) ? new Set(mode === "appeal" ? [cur] : []) : new Set(c);
      renderRcpt(); if (mode === "group") renderChat(); return;
    }
    if (t.closest("#insert")) { const d = modelDraft(), ta = $("#edit"); ta.value = d.text; edits[key()] = d.text; grow(ta); ta.focus(); ta.setSelectionRange(0, 0); ta.scrollTop = 0; return; }
    if (t.closest("#notours")) { reassignOpen = true; renderAnswer(); $("#to")?.focus(); return; }
    if (t.closest("#cancel")) { reassignOpen = false; return renderAnswer(); }
    if (t.closest("#move")) return reassign($("#to").value);
  });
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
      if (M.members(g0).length > 1) { mode = "group"; cur = g0.gid; } else { mode = "appeal"; cur = g0.appeal_ids[0]; }
    } else { dept = "IT"; cur = deptAppeals().todo[0]?.id || null; }
    select(mode, cur);
    setInterval(poll, 4000);
  })();
})();
