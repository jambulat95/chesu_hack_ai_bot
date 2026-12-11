/* UniPulse · Обзор руководства (облик — макет Claude Design «UniPulse Dashboard», 11.12).
   Все числа считаются из данных пайплайна: живой сервер (/api/data) → иначе web/data/demo.js.
   Ничего не выдумывается: где в макете стояли цифры, которых у системы нет
   («время до ответа», «412 скрытых данных»), стоят реальные факты прогона. */
(function () {
  "use strict";
  const DAY = 864e5;
  const SEM_START = new Date("2026-09-01T00:00:00");
  const SHORT = {
    IT: "ИТ-служба", AHCH: "АХЧ", UMU: "Учебно-методическое упр.", DEK: "Деканаты",
    FIN: "Бухгалтерия", DORM: "Общежития", FOOD: "Комбинат питания", LIB: "Библиотека",
    SEC: "Служба безопасности", UNKNOWN: "Не определено",
  };
  const TYPES = [["c", "complaint", "Жалобы", "жалоб", "var(--ink)"], ["q", "question", "Вопросы", "вопросов", "var(--seg-q)"], ["r", "request", "Просьбы", "просьб", "var(--seg-r)"]];
  const PII = [["<ФИО>", "ФИО"], ["<ТЕЛЕФОН>", "телефон"], ["<EMAIL>", "email"], ["<ЗАЧЁТКА>", "№ зачётки"], ["<ГРУППА>", "группа"], ["<ДОКУМЕНТ>", "документ"]];
  const H = 170; // высота графика, px (12.12: ниже, чтобы главное вошло в первый экран)

  const parse = (s) => new Date(String(s).replace(" ", "T"));
  const pad = (n) => String(n).padStart(2, "0");
  const dm = (d) => `${pad(d.getDate())}.${pad(d.getMonth() + 1)}`;
  const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const mondayOf = (d) => { const x = dayStart(d); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; };
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const MASK_L = { "ФИО": "ФИО", "ТЕЛЕФОН": "телефон", "EMAIL": "email", "ЗАЧЁТКА": "№ зачётки", "ГРУППА": "группа", "ДОКУМЕНТ": "документ" };
  const masked = (s) => esc(s).replace(/&lt;([А-ЯЁA-Z]+)&gt;/g, (_, k) => `<span class="mask" title="Скрыто до обработки: в модель и в интерфейс не попадает">[${MASK_L[k] || k.toLowerCase()}]</span>`);
  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100, b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b > 1 && b < 5) return few;
    if (b === 1) return one;
    return many;
  }
  const nAppeals = (n) => `${n} ${plural(n, "обращение", "обращения", "обращений")}`;
  const fmtNum = (x, digits = 1) => x.toFixed(digits).replace(".", ",");
  function splitLabel(label) {
    const i = String(label).lastIndexOf(" — ");
    return i > 0 ? { what: label.slice(0, i), where: label.slice(i + 3) } : { what: label, where: "" };
  }
  // название от модели может быть без « — место»: тогда место — здание карточки
  const withPlace = (p) => { const l = splitLabel(p.label); return l.where ? l : { what: l.what, where: p.building || "" }; };
  const shortRoom = (pl) => String(pl || "").replace(/^Корпус \d+, /, "");

  /* ── состояние ── */
  let D = null, live = false, version = null, actions = [], loadedAt = new Date();
  const st = { period: "30", hidden: {}, hover: null, q: "", open: null, showAll: false };
  (function readHash() {
    const h = location.hash;
    const p = (h.match(/p=(7|30|sem)/) || [])[1]; if (p) st.period = p;
    const o = (h.match(/open=([\w-]+)/) || [])[1]; if (o) st.open = o;
  })();
  const writeHash = () => history.replaceState(null, "", `#p=${st.period}${st.open ? "&open=" + st.open : ""}`);

  /* ── расчёт фактов периода ── */
  function compute() {
    const now = parse(D.meta.last_appeal);
    const end = new Date(dayStart(now).getTime() + DAY);
    let from, prevFrom = null, label, deltaWord;
    if (st.period === "7") { from = new Date(end - 7 * DAY); prevFrom = new Date(from - 7 * DAY); label = "7 дней"; deltaWord = "к прошлой неделе"; }
    else if (st.period === "30") { from = new Date(end - 30 * DAY); prevFrom = new Date(from - 30 * DAY); label = "30 дней"; deltaWord = "к прошлым 30 дням"; }
    else { from = SEM_START; label = "семестр"; }
    const inWin = (d) => d >= from && d < end;

    const byId = new Map();
    D.appeals.forEach((a) => { a._d = parse(a.date); byId.set(a.id, a); });
    const appealsIn = D.appeals.filter((a) => inWin(a._d));
    const prevCount = prevFrom ? D.appeals.filter((a) => a._d >= prevFrom && a._d < from).length : null;

    // повторы: обращения инцидентов «снова» — для подписи пиков
    const repeatIds = new Set();
    D.problems.forEach((p) => (p.repeat_after_fix?.appeal_ids || []).forEach((id) => repeatIds.add(id)));
    const pById = new Map(D.problems.map((p) => [p.problem_id, p]));

    // столбики: дни (7/30) или недели (семестр)
    const buckets = [];
    if (st.period === "sem") {
      const lastMon = mondayOf(now);
      for (let t = mondayOf(SEM_START); t <= lastMon; t = new Date(t.getTime() + 7 * DAY)) {
        const e = new Date(t.getTime() + 7 * DAY);
        buckets.push({ start: t, end: e, date: `неделя с ${dm(t)}`, partial: now < new Date(e - DAY) });
      }
      buckets.forEach((b, i) => { b.label = b.partial ? "идёт" : i % 3 === 0 ? dm(b.start) : ""; });
    } else {
      const n = st.period === "7" ? 7 : 30;
      for (let i = 0; i < n; i++) {
        const s = new Date(from.getTime() + i * DAY);
        buckets.push({ start: s, end: new Date(s.getTime() + DAY), date: dm(s) });
      }
      buckets.forEach((b, i) => { b.label = n === 7 || i % 5 === 0 || i === n - 1 ? dm(b.start) : ""; });
    }
    buckets.forEach((b) => {
      b.c = b.q = b.r = b.u = 0; b.byProblem = {}; b.ids = [];
    });
    const bucketOf = (d) => buckets.find((b) => d >= b.start && d < b.end);
    appealsIn.forEach((a) => {
      const b = bucketOf(a._d); if (!b) return;
      const t = TYPES.find((x) => x[1] === a.intent);
      b[t ? t[0] : "u"]++;
      b.ids.push(a.id);
      if (a.problem_id) b.byProblem[a.problem_id] = (b.byProblem[a.problem_id] || 0) + 1;
    });
    buckets.forEach((b) => {
      b.total = b.c + b.q + b.r + b.u;
      const top = Object.entries(b.byProblem).sort((x, y) => y[1] - x[1])[0];
      if (top && top[1] >= 2) {
        const p = pById.get(top[0]);
        const rep = b.ids.some((id) => repeatIds.has(id) && byId.get(id).problem_id === top[0]);
        b.note = `${splitLabel(p.label).what}: ${nAppeals(top[1])}${rep ? " · повтор" : ""}`;
        b.noteProblem = top[0];
      }
    });

    // проблемы периода — порядок «что решать первым»: обращений × (0.5 + свежесть) × охват × повтор
    const problems = D.problems.map((p) => {
      const ids = p.appeal_ids.filter((id) => { const a = byId.get(id); return a && inWin(a._d); });
      if (!ids.length) return null;
      const det = p.priority_detail || {};
      const score = ids.length * (0.5 + (det.freshness ?? 0)) * (det.coverage ?? 1) * (det.repeat ?? 1);
      const repeatIn = !!p.repeat_after_fix && (p.repeat_after_fix.appeal_ids || []).some((id) => ids.includes(id));
      return Object.assign({}, p, { ids, n: ids.length, score, repeatIn, lbl: withPlace(p), dept: SHORT[p.department_id] || p.department_name });
    }).filter(Boolean).sort((a, b) => b.score - a.score || b.n - a.n);

    // типы
    const mix = { c: 0, q: 0, r: 0, u: 0 };
    appealsIn.forEach((a) => { const t = TYPES.find((x) => x[1] === a.intent); mix[t ? t[0] : "u"]++; });

    // отделы
    const dep = {};
    appealsIn.forEach((a) => { const k = a.route?.department_id || "UNKNOWN"; dep[k] = (dep[k] || 0) + 1; });
    const depts = Object.entries(dep).filter(([k]) => k !== "UNKNOWN").map(([id, n]) => ({ id, name: SHORT[id] || id, n })).sort((a, b) => b.n - a.n);
    const unknown = dep.UNKNOWN || 0;

    // скрытые персональные данные: считаем плейсхолдеры в маскированных текстах периода
    const pii = PII.map(([ph, k]) => ({ k, v: appealsIn.reduce((s, a) => s + a.text.split(ph).length - 1, 0) })).filter((x) => x.v > 0);
    const piiAppeals = appealsIn.filter((a) => PII.some(([ph]) => a.text.includes(ph))).length;

    // ждут ответа: группы с обращениями периода, ещё не одобренные оператором
    // ответ — это reply (одному студенту) или approve (всей группе); группа ждёт, пока есть неотвеченные обращения
    const answered = new Set();
    actions.forEach((a) => { if (a.type === "approve" || a.type === "reply") (a.appeal_ids || []).forEach((id) => answered.add(id)); });
    const waiting = D.groups.map((g) => {
      const ids = g.appeal_ids.filter((id) => { const a = byId.get(id); return a && inWin(a._d) && !answered.has(id); });
      return ids.length ? { g, n: ids.length, rep: (g.appeal_ids || []).some((id) => repeatIds.has(id)) } : null;
    }).filter(Boolean).sort((a, b) => b.rep - a.rep || b.n - a.n);
    const waitingAll = D.appeals.filter((a) => !answered.has(a.id)).length; // значок очереди: неотвеченные обращения

    // повтор после починки: сначала в периоде, иначе последний известный
    const repAll = D.problems.filter((p) => p.repeat_after_fix);
    const repIn = problems.filter((p) => p.repeatIn);
    const repeat = repIn[0] || repAll[0] || null;

    const inProblems = appealsIn.filter((a) => a.problem_id).length;
    return {
      now, from, end, label, deltaWord, appealsIn, n: appealsIn.length, prevCount,
      delta: prevCount ? Math.round(((appealsIn.length - prevCount) / prevCount) * 100) : null,
      buckets, problems, mix, depts, unknown, pii, piiAppeals, waiting, waitingAll,
      repeat, repeatOutside: repeat && !repIn.length, nRepeatIn: repIn.length,
      inProblems, share: appealsIn.length ? Math.round((inProblems / appealsIn.length) * 100) : 0,
      byId,
    };
  }

  /* ── отрисовка ── */
  const app = document.getElementById("app");
  let S = null;

  function render() {
    S = compute();
    const range = `${dm(S.from)}–${dm(S.now)}.${S.now.getFullYear()}`;
    const src = live ? `данные сервера · обновлено в ${hm(loadedAt)}` : "демо-файл, сервер не запущен";
    app.innerHTML = `
      <header class="top">
        <div><h1>Обзор</h1><div class="sub">${range} · ${src}</div></div>
        <label class="search"><svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="#8C8C86" stroke-width="1.6" aria-hidden="true"><circle cx="7" cy="7" r="5"></circle><path d="M11 11l3.5 3.5"></path></svg>
          <input id="q" placeholder="Поиск: текст, A-0187, G001" value="${esc(st.q)}" aria-label="Поиск по обращениям и проблемам"></label>
        <div class="seg" role="group" aria-label="Период">${[["7", "7 дней"], ["30", "30 дней"], ["sem", "Семестр"]].map(([k, l]) => `<button data-period="${k}" aria-pressed="${st.period === k}">${l}</button>`).join("")}</div>
        <button class="btn-line" id="export">Экспорт CSV</button>
      </header>
      <div class="tiles">
        ${heroHTML()}
        ${repeatHTML()}
      </div>
      <div class="tiles">
        ${topHTML()}
        ${waitingHTML()}
        ${mixHTML()}
        ${deptsHTML()}
        ${piiHTML()}
        ${engineHTML()}
        ${trustHTML()}
      </div>`;
    renderPlot();
    animateNumbers();
    sideStatus();
    if (st.open) openDrawer(st.open, false);
  }

  const lastNum = new Map();
  let firstPaint = true;
  function animateNumbers() {
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    document.querySelectorAll("[data-count]").forEach((el) => {
      const k = el.dataset.count, to = +el.textContent;
      if (isNaN(to)) return;
      const had = lastNum.has(k), from = had ? lastNum.get(k) : firstPaint ? 0 : to;
      lastNum.set(k, to);
      if (from === to || reduce) return;
      if (had) { el.classList.add("bump"); el.closest(".prow, .card")?.classList.add("bumped"); }
      const t0 = performance.now(), dur = had ? 700 : 900;
      el.textContent = from;
      const step = (t) => { const x = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - x, 3);
        el.textContent = Math.round(from + (to - from) * e); if (x < 1) requestAnimationFrame(step); };
      requestAnimationFrame(step);
      setTimeout(() => { el.textContent = to; }, dur + 150);   // страховка: вкладка в фоне не крутит кадры
    });
    if (firstPaint) { app.classList.add("intro"); setTimeout(() => app.classList.remove("intro"), 1600); }
    firstPaint = false;
  }

  function heroHTML() {
    const up = S.delta != null;
    const delta = S.delta == null ? (st.period === "sem" ? `${S.buckets.length} ${plural(S.buckets.length, "неделя", "недели", "недель")} с ${dm(SEM_START)}` : "")
      : `${S.delta > 0 ? "+" : S.delta < 0 ? "−" : "±"}${Math.abs(S.delta)}% ${S.deltaWord}`;
    return `<section class="card hero w7">
      <div class="hero-top">
        <div><span class="lbl">Обращения студентов · ${S.label}</span>
          <div class="num"><span class="total" data-count="total">${S.n}</span><span class="delta ${up ? "up" : ""}">${delta}</span></div></div>
        <div class="legend">${TYPES.map(([k, , l, , col]) => `<button data-type="${k}" aria-pressed="${!st.hidden[k]}"><span class="sw" style="background:${col}"></span>${l}<span class="v">${S.mix[k]}</span></button>`).join("")}</div>
      </div>
      <div class="chart">
        <div class="ticks" id="ticks"></div>
        <div class="plot-wrap"><div class="plot" id="plot"></div><div class="xlabels" id="xlabels"></div></div>
      </div>
    </section>`;
  }

  function renderPlot() {
    const plot = document.getElementById("plot"); if (!plot) return;
    const B = S.buckets, n = B.length;
    const vis = (b) => (st.hidden.c ? 0 : b.c) + (st.hidden.q ? 0 : b.q) + (st.hidden.r ? 0 : b.r) + b.u;
    const mx = Math.max(4, ...B.map(vis)), top = Math.ceil(mx / 4) * 4;
    const px = (v) => (v / top) * H;
    const peak = B.reduce((best, b, k) => (vis(b) > vis(B[best]) ? k : best), 0);
    const gap = n > 20 ? 6 : 14;
    plot.style.gap = gap + "px";
    document.getElementById("xlabels").style.gap = gap + "px";
    document.getElementById("ticks").innerHTML = [top, top * 0.75, top * 0.5, top * 0.25, 0].map((v) => `<span>${Math.round(v)}</span>`).join("");
    plot.classList.toggle("hovering", st.hover != null);
    plot.innerHTML = `<div class="grid-lines"><div></div><div></div><div></div><div></div><div></div></div>` + B.map((b, k) => {
      const v = vis(b);
      let tip = "";
      if (st.hover === k) {
        const want = px(v) + 14, TH = b.note ? 176 : 150;
        let pos;
        if (want <= H - TH) pos = `bottom:${want}px;left:50%;transform:${k < n * 0.15 ? "translateX(-20%)" : k > n * 0.8 ? "translateX(-80%)" : "translateX(-50%)"}`;
        else { const right = k < n * 0.6; pos = `bottom:${H - TH}px;left:${right ? "100%" : "0%"};transform:${right ? "translateX(10px)" : "translateX(calc(-100% - 10px))"}`; }
        tip = `<div class="tip" style="${pos}">
          <div class="t1"><span>${esc(b.date)}${b.partial ? " · идёт" : ""}</span><b>${b.total}</b></div>
          ${b.note ? `<span class="note">${esc(b.note)}</span>` : ""}
          <div class="rows"><div><span>Жалобы</span><span>${b.c}</span></div><div><span>Вопросы</span><span>${b.q}</span></div><div><span>Просьбы</span><span>${b.r}</span></div>${b.u ? `<div><span>Не определено</span><span>${b.u}</span></div>` : ""}</div>
        </div>`;
      }
      const mark = st.hover == null && k === peak && v > 0 ? `<span class="peak" style="bottom:${px(v) + 8}px">${b.total}</span>` : "";
      return `<div class="bar ${st.hover === k ? "on" : ""} ${b.partial ? "partial" : ""}" data-k="${k}" ${b.noteProblem ? `data-open="${b.noteProblem}"` : ""} style="${b.noteProblem ? "cursor:pointer" : ""}">
        <div class="stack"><div class="u" style="height:${px(b.u)}px"></div><div class="r" style="height:${px(st.hidden.r ? 0 : b.r)}px"></div><div class="q" style="height:${px(st.hidden.q ? 0 : b.q)}px"></div><div class="c" style="height:${px(st.hidden.c ? 0 : b.c)}px"></div></div>
        ${tip}${mark}</div>`;
    }).join("");
    document.getElementById("xlabels").innerHTML = B.map((b) => `<span>${esc(b.label)}</span>`).join("");
  }

  function topHTML() {
    const q = st.q.trim().toLowerCase();
    let list = S.problems, head = "Что решать первым", hint = "по масштабу, свежести, охвату и повтору", extra = "";
    if (q) {
      list = S.problems.filter((p) => p.label.toLowerCase().includes(q) || p.problem_id.toLowerCase() === q
        || p.ids.some((id) => id.toLowerCase() === q || S.byId.get(id).text.toLowerCase().includes(q)));
      const singles = S.appealsIn.filter((a) => !a.problem_id && (a.id.toLowerCase() === q || a.text.toLowerCase().includes(q)));
      head = `Найдено по «${esc(st.q.trim())}»`;
      hint = `${list.length} ${plural(list.length, "проблема", "проблемы", "проблем")} за ${S.label}`;
      if (singles.length) extra = `<p class="empty">Ещё ${singles.length} ${plural(singles.length, "одиночное обращение", "одиночных обращения", "одиночных обращений")} вне проблем: ${singles.slice(0, 6).map((a) => `<a class="id" href="../operator/#${encodeURIComponent(a.gid || a.id)}">${esc(a.id)}</a>`).join(", ")}${singles.length > 6 ? "…" : ""} — в очереди оператора.</p>`;
    }
    const shown = st.showAll || q ? list.slice(0, 15) : list.slice(0, 5);
    const max = Math.max(1, ...shown.map((p) => p.n));
    const rows = shown.map((p, i) => `<button class="prow ${p.repeatIn ? "rep" : ""}" data-open="${esc(p.problem_id)}">
        <span class="rk">${pad(i + 1)}</span>
        <span class="body">
          <span class="ttl"><span>${esc(p.lbl.what)}</span>${p.repeatIn ? `<span class="pill-hot">повтор</span>` : ""}${p.common_cause ? `<span class="pill-soft">общая причина?</span>` : ""}</span>
          <span class="meter"><span class="track"><span class="fill" style="display:block;width:${(p.n / max) * 100}%"></span></span><span class="meta">${esc(p.lbl.where || "место не указано")} · ${esc(p.dept)}</span></span>
        </span>
        <span class="n" data-count="p:${esc(p.problem_id)}">${p.n}</span></button>`).join("");
    const more = !q && list.length > 5 ? `<button class="more-link" id="more">${st.showAll ? "Свернуть" : `Все ${list.length} ${plural(list.length, "проблема", "проблемы", "проблем")} за период`}</button>` : "";
    return `<section class="card w7">
      <div class="hd"><h2>${head}</h2><span class="hint">${hint}</span></div>
      <div class="top5">${rows || `<p class="empty">${q ? "Ничего не нашлось среди проблем периода." : "За этот период системных проблем нет: обращения разовые."}</p>`}</div>
      ${extra}${more}
    </section>`;
  }

  function waitingHTML() {
    const W = S.waiting, nGroups = W.length, nApp = W.reduce((s, x) => s + x.n, 0);
    const items = W.slice(0, 3).map(({ g, n, rep }) => {
      const what = splitLabel(g.title).what.replace(/\s*<[^>]+>[,.]?/g, "").trim();
      const where = shortRoom((g.places || []).slice(-1)[0] || "");
      return `<a href="../operator/#${encodeURIComponent(g.gid)}"><span class="d ${rep ? "hot" : ""}"></span><span class="t">${esc(what)}${where ? `<small>${esc(where)}</small>` : ""}</span><span class="k">${n} обр.</span></a>`;
    }).join("");
    return `<section class="card dark w5">
      <div class="hd"><h2>Ждут ответа операторов</h2></div>
      <div class="big2"><b data-count="waiting">${nGroups}</b><span>${plural(nGroups, "группа", "группы", "групп")} с готовым черновиком.<br>Ответа ждут ${nAppeals(nApp)}</span></div>
      <div class="list">${items || `<p class="empty" style="color:var(--dark-ink-2)">Все черновики периода одобрены.</p>`}
        <a class="cta" href="../operator/">Открыть очередь</a></div>
    </section>`;
  }

  function mixHTML() {
    const m = S.mix;
    return `<section class="card w4">
      <h2>По типу</h2>
      <div class="mixbar"><div style="flex:${m.c};background:var(--ink)"></div><div style="flex:${m.q};background:var(--seg-q)"></div><div style="flex:${m.r};background:var(--seg-r)"></div>${m.u ? `<div style="flex:${m.u};background:var(--seg-u)"></div>` : ""}</div>
      <div class="mix3">${TYPES.map(([k, , , w]) => `<div><b data-count="mix:${k}">${m[k]}</b><span>${w}</span></div>`).join("")}</div>
      ${m.u ? `<p class="empty" style="margin:0">ещё ${m.u} — тип не определён, разбирает оператор</p>` : ""}
    </section>`;
  }

  function deptsHTML() {
    const top = S.depts.slice(0, 5), max = Math.max(1, ...top.map((d) => d.n), S.unknown);
    const row = (name, n, cls = "") => `<div class="dep ${cls}"><div class="row"><span>${esc(name)}</span><b>${n}</b></div><div class="track"><div class="fill" style="width:${(n / max) * 100}%"></div></div></div>`;
    return `<section class="card w4">
      <div class="hd"><h2>Нагрузка отделов</h2><span class="hint">обращений</span></div>
      <div class="depts">${top.map((d) => row(d.name, d.n)).join("")}${S.unknown ? row("Отдел не определён", S.unknown, "unk") : ""}</div>
    </section>`;
  }

  function piiHTML() {
    const total = S.pii.reduce((s, x) => s + x.v, 0);
    return `<section class="card w4">
      <div><h2>Скрыто данных</h2><div class="hint" style="margin-top:4px">до того, как текст увидит человек или модель</div></div>
      <span class="big" data-count="pii">${total}</span>
      ${total ? `<div class="chips">${S.pii.map((p) => `<span><span class="k">${esc(p.k)}</span><b>${p.v}</b></span>`).join("")}</div>
        <p class="empty" style="margin:0">в ${nAppeals(S.piiAppeals)} из ${S.n}</p>` : `<p class="empty">За период в обращениях не было ФИО, телефонов и номеров документов.</p>`}
    </section>`;
  }

  function repeatHTML() {
    const p = S.repeat;
    if (!p) return `<section class="card w5 rep-card"><h2>Повтор после починки</h2><p class="empty">Повторов не найдено: ни одно место не начало жаловаться снова после прежнего инцидента.</p></section>`;
    const r = p.repeat_after_fix;
    // первый инцидент может лежать в другой проблеме (разведены штрафом за время) — показываем его на той же ленте
    const other = r.repeat_of_problem ? D.problems.find((x) => x.problem_id === r.repeat_of_problem) : null;
    const pool = (p.incidents || []).concat(other ? (other.incidents || []).filter((i) => i.gid === r.repeat_of) : []);
    /* живое обращение-повтор ещё не стало инцидентом (incident_id пуст) — рисуем его точкой «снова» из самих обращений */
    if (!r.incident_id && (r.appeal_ids || []).length) {
      const ds = r.appeal_ids.map((id) => D.appeals.find((a) => a.id === id)?.date).filter(Boolean).sort();
      if (ds.length) pool.push({ gid: "__live", start: ds[0], n: r.appeal_ids.length, places: r.places || [] });
    }
    const hotId = r.incident_id || "__live";
    const inc = pool.sort((x, y) => (x.start > y.start ? 1 : -1)).slice(-6), n = inc.length;
    const what = splitLabel(p.label).what, room = shortRoom(r.places.join(", "));
    const src = pool.find((i) => i.gid === r.repeat_of) || { start: r.earlier_start };
    return `<section class="card w5 rep-card hot" data-open="${esc(p.problem_id)}" style="cursor:pointer">
      <div class="hd">
        <div><h2>Повтор после починки</h2>
          <div class="rep-sub" style="margin-top:4px">«${esc(what)}» — в ${esc(room)} уже был инцидент ${src.start ? dm(parse(src.start)) : ""}, через ${r.gap_days} дн. там снова жалуются («снова», «опять» в ${nAppeals(r.marker_ids.length)}).${S.repeatOutside ? " Вне выбранного периода." : ""} В кружке — обращений в инциденте.</div></div>
        <span class="pill-hot" style="padding:5px 12px;font-size:12px">проверить, устранена ли причина</span>
      </div>
      <div class="tl" style="grid-template-columns:repeat(${n},1fr)">
        <div class="axis" style="left:${50 / n}%;right:${50 / n}%"></div>
        ${inc.map((i) => {
          const cls = i.gid === hotId ? "hot" : i.gid === r.repeat_of ? "src" : "";
          const where = shortRoom(i.places.find((pl) => /ауд\./.test(pl)) || i.places[0] || "");
          const tag = cls === "hot" ? "снова" : cls === "src" ? "первый инцидент" : "";
          return `<div class="ev ${cls}"><span class="c">${i.n}</span><div><div class="dt">${dm(parse(i.start))}</div><div class="wh">${esc(where)}</div>${tag ? `<div class="tag">${tag}</div>` : ""}</div></div>`;
        }).join("")}
      </div>
      <div class="rep-foot">
        <span><b data-count="rep">${(p.appeal_ids || []).length}</b> обращ. в проблеме</span>
        <span>${esc(SHORT[p.department_id] || p.department_name || "")}</span>
        ${p.regulation?.sla ? `<span>срок: ${esc(p.regulation.sla.split(",")[0].toLowerCase())}</span>` : ""}
        <span class="go">Досье →</span>
      </div>
    </section>`;
  }

  function engineHTML() {
    const t = D.meta.timings_sec || {}, sec = Object.values(t).reduce((s, x) => s + (x || 0), 0);
    const doubt = (D.meta.n_possibly_related || 0) + (D.meta.n_needs_review || 0);
    return `<section class="card w4">
      <h2>Разбор системой</h2>
      <div style="display:flex;align-items:baseline;gap:8px"><span class="big">${fmtNum(sec)}</span><span style="font-size:20px;font-weight:500;color:var(--ink-2)">с</span></div>
      <div class="hint" style="margin-top:-12px">на все ${D.meta.n_appeals} обращений: маскирование, место, отдел, группы, черновики</div>
      <div class="kv">
        <div><span>В системных проблемах</span><b>${S.share}%</b></div>
        <div><span>Связь под вопросом</span><b>${doubt}</b></div>
        <div><span>Черновики</span><b>${esc(D.meta.no_llm ? "шаблон" : "модель")}</b></div>
      </div>
    </section>`;
  }

  /* «почему НЕ объединили»: по одному примеру каждого запрета — сначала у проблем периода */
  function trustHTML() {
    const pool = S.problems.concat(D.problems), out = [];
    for (const kind of ["то же место, другая суть", "другое здание"]) {
      for (const p of pool) {
        const w = (p.why_not || []).filter((x) => x.kind === kind).sort((a, b) => (b.similarity || 0) - (a.similarity || 0))[0];
        if (w) { out.push({ p, w }); break; }
      }
    }
    const H = (D.common_causes || [])[0];
    if (!out.length && !H) return "";
    const hyp = H ? `<li data-open="${esc(H.problem_ids[0])}" style="cursor:pointer"><span class="pill-soft">возможна общая причина</span>
        ${esc(H.title.replace(/^Возможна общая причина:\s*/, ""))} <span class="muted">· <span class="id">${esc(H.problem_ids.join(", "))}</span> · уверенность ${esc(H.confidence)}</span>
        <div class="r">${esc(H.reason)}</div></li>` : "";
    return `<section class="card w8">
      <div class="hd"><h2>Почему НЕ объединили</h2><span class="hint">похожие обращения, которые система оставила раздельно</span></div>
      <ul class="whynot">${out.map(({ p, w }) => `<li data-open="${esc(p.problem_id)}" style="cursor:pointer">
        <q>${masked(w.text)}</q> <span class="muted">· ${esc(w.place || "место не указано")} · <span class="id">${esc((w.ids || []).join(", "))}</span></span>
        <div class="r">не вошло в «${esc(splitLabel(p.label).what)}» (${esc(p.problem_id)}): ${esc(w.reason)}</div></li>`).join("")}${hyp}</ul>
      <p class="empty" style="margin:0">Одно место — не причина объединять. Разные здания не объединяются никогда.</p>
    </section>`;
  }

  /* ── боковая панель: статус и счётчик очереди ── */
  function sideStatus() {
    const el = document.getElementById("status");
    const last = parse(D.meta.last_appeal);
    el.className = "status" + (live ? " on" : "");
    el.innerHTML = live
      ? `<div class="h"><span class="dot"></span>Разбор работает</div><span class="t">Последнее обращение ${dm(last)} в ${hm(last)}. Новые появляются здесь сами.</span>`
      : `<div class="h"><span class="dot"></span>Сервер не запущен</div><span class="t">Показан демо-файл. Живые обращения появятся после запуска сервера.</span>`;
    const b = document.getElementById("nav-queue");
    b.hidden = !S.waitingAll; b.textContent = S.waitingAll;
  }

  /* ── карточка проблемы ── */
  const drawer = document.getElementById("drawer"), scrim = document.getElementById("scrim");
  function openDrawer(id, push = true) {
    const p = D.problems.find((x) => x.problem_id === id);
    if (!p) { st.open = null; writeHash(); return; }
    st.open = id; if (push) writeHash();
    const lbl = splitLabel(p.label), rank = S.problems.findIndex((x) => x.problem_id === id);
    const [a, b] = (p.period || []).map(parse);
    const recs = String(p.recommendation || "").split(/(?<=\.)\s+(?=[А-ЯA-Z])/).filter((x) => x && !/^Ответственный отдел/.test(x));
    const r = p.repeat_after_fix;
    drawer.innerHTML = `
      <div class="dr-top">${rank >= 0 ? `<b style="color:var(--ink)">№ ${rank + 1} из ${S.problems.length}</b>` : ""}<span class="id">${esc(p.problem_id)}</span><span>${esc(p.department_name)}</span>${p.priority_level ? `<span>· приоритет ${esc(p.priority_level)}</span>` : ""}<button class="x" id="close" aria-label="Закрыть">×</button></div>
      <h2>${esc(lbl.what)}${lbl.where ? ` <span class="where">— ${esc(lbl.where)}</span>` : ""}</h2>
      ${r ? `<p class="rep-sub" style="margin:0"><span class="pill-hot">повтор</span> ${esc(r.reason)}</p>` : ""}
      ${p.common_cause ? `<p class="rep-sub" style="margin:0"><span class="pill-soft">возможна общая причина</span> ${esc(p.common_cause.title.replace(/^Возможна общая причина:\s*/, ""))} — уверенность ${esc(p.common_cause.confidence)}. Связанные карточки: ${p.common_cause.other_problem_ids.map((x) => `<a href="#" class="id" data-open="${esc(x)}">${esc(x)}</a>`).join(", ")}. Карточки не объединены — это гипотеза для проверки.</p>` : ""}
      <dl class="facts" style="margin:0">
        <div><dt>Масштаб</dt><dd>${nAppeals(p.size)}${p.n_incidents ? ` · ${p.n_incidents} инц.` : ""}</dd></div>
        <div><dt>Период</dt><dd>${a ? (dm(a) === dm(b) ? dm(a) : `${dm(a)}–${dm(b)}`) : "—"}</dd></div>
        <div><dt>Где</dt><dd>${esc((p.places || []).length ? (p.building ? `${p.building}${p.rooms?.length ? ", ауд. " + p.rooms.join(", ") : ""}` : p.places.join("; ")) : "место не указано")}</dd></div>
        <div><dt>Срок по регламенту</dt><dd>${esc(p.regulation?.sla || "регламента нет")}</dd></div>
      </dl>
      <div class="sec"><h3>Что пишут студенты</h3><ul class="quotes">${(p.quotes || []).map((x) => `<li><q>${masked(x.text)}</q><span class="src"><span class="id">${esc(x.id)}</span> · ${esc(x.place || "место не указано")}</span></li>`).join("")}</ul></div>
      <div class="sec"><h3>Что предлагает система</h3>${recs.length ? `<ol class="recs">${recs.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>` : `<p class="empty">Регламента и похожих закрытых случаев не нашлось — решает отдел.</p>`}</div>
      ${p.precedent ? `<div class="sec"><h3>Похожий закрытый случай</h3><ul class="why"><li><b>${esc(p.precedent.id)} · ${esc(p.precedent.title)}</b>${p.precedent.location ? ` · ${esc(p.precedent.location)}` : ""} · закрыт ${esc(p.precedent.closed)} за ${esc(p.precedent.days)} дн.: ${esc(p.precedent.resolution)}</li>${p.history_here ? `<li><span class="pill-hot">здесь же</span> в этом месте такой случай уже закрывали — проверить, устранили ли причину</li>` : ""}</ul></div>` : ""}
      <div class="sec"><h3>Почему объединили</h3><ul class="why">${(p.why_merged || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
      ${(p.why_not || []).length ? `<div class="sec"><h3>Почему НЕ объединили с похожими</h3><ul class="whynot">${p.why_not.map((w) => `<li><q>${masked(w.text)}</q> <span class="muted">· ${esc(w.place || "место не указано")} · <span class="id">${esc((w.ids || []).join(", "))}</span></span><div class="r">${esc(w.reason)}</div></li>`).join("")}</ul></div>` : ""}
      <div class="sec"><h3>Обращения · ${p.appeal_ids.length}</h3><p class="ids">${p.appeal_ids.map(esc).join(", ")}</p></div>
      <p class="empty" style="margin:0">Связи — гипотезы системы с обоснованием. Подтверждает или разделяет группу оператор.</p>
      <div class="dr-foot"><a href="../operator/#${encodeURIComponent((p.groups || [])[0] || p.problem_id)}">Открыть в очереди оператора</a></div>`;
    drawer.hidden = false;
    requestAnimationFrame(() => { drawer.classList.add("on"); scrim.classList.add("on"); });
    if (push) setTimeout(() => document.getElementById("close")?.focus(), 50);
  }
  function closeDrawer() {
    st.open = null; writeHash();
    drawer.classList.remove("on"); scrim.classList.remove("on");
    setTimeout(() => { if (!st.open) drawer.hidden = true; }, 260);
  }

  /* ── экспорт CSV: проблемы периода с исходными ID ── */
  function exportCSV() {
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const rows = [["problem_id", "проблема", "место", "отдел", "обращений_за_период", "инцидентов", "приоритет", "повтор_после_починки", "срок_по_регламенту", "рекомендация", "appeal_ids"]];
    S.problems.forEach((p) => rows.push([p.problem_id, p.lbl.what, p.lbl.where, p.department_name, p.n, p.n_incidents, p.priority_level, p.repeat_after_fix ? "да" : "нет", p.regulation?.sla, p.recommendation, p.ids.join(" ")]));
    const blob = new Blob(["﻿" + rows.map((r) => r.map(q).join(";")).join("\n")], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob);
    a.download = `unipulse_problems_${st.period}_${S.now.toISOString().slice(0, 10)}.csv`; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  /* ── события ── */
  document.addEventListener("click", (e) => {
    const t = e.target;
    if (t.closest("#close") || t === scrim) return closeDrawer();
    const per = t.closest("[data-period]"); if (per) { st.period = per.dataset.period; st.hover = null; st.showAll = false; writeHash(); return render(); }
    const ty = t.closest("[data-type]"); if (ty) { const k = ty.dataset.type; st.hidden[k] = !st.hidden[k]; ty.setAttribute("aria-pressed", String(!st.hidden[k])); return renderPlot(); }
    if (t.closest("#more")) { st.showAll = !st.showAll; return render(); }
    if (t.closest("#export")) return exportCSV();
    const o = t.closest("[data-open]"); if (o) { e.preventDefault(); return openDrawer(o.dataset.open); }
    if (t.closest(".drawer")) return;
  });
  app.addEventListener("mouseover", (e) => {
    const b = e.target.closest(".bar"); if (!b) return;
    const k = +b.dataset.k; if (st.hover !== k) { st.hover = k; renderPlot(); }
  });
  app.addEventListener("mouseout", (e) => {
    if (e.target.closest?.("#plot") && !e.relatedTarget?.closest?.("#plot") && st.hover != null) { st.hover = null; renderPlot(); }
  });
  let qTimer = null;
  app.addEventListener("input", (e) => {
    if (e.target.id !== "q") return;
    st.q = e.target.value;
    clearTimeout(qTimer);
    qTimer = setTimeout(() => {
      const pos = e.target.selectionStart;
      render();
      const inp = document.getElementById("q"); inp.focus(); inp.setSelectionRange(pos, pos);
    }, 180);
  });
  app.addEventListener("keydown", (e) => {
    if (e.target.id !== "q" || e.key !== "Enter") return;
    const v = st.q.trim().toUpperCase();
    if (/^G\d+$/.test(v)) return openDrawer(v);
    const a = D.appeals.find((x) => x.id === v); if (a?.problem_id) return openDrawer(a.problem_id);
    const first = document.querySelector(".prow"); if (first) openDrawer(first.dataset.open);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && st.open) closeDrawer(); });

  /* ── данные ── */
  function loadScript(src) {
    return new Promise((ok, fail) => { const el = document.createElement("script"); el.src = src; el.onload = ok; el.onerror = fail; document.head.appendChild(el); });
  }
  async function getJSON(url) { const r = await fetch(url, { cache: "no-store" }); if (!r.ok) throw new Error(r.status); return r.json(); }
  async function load() {
    try {
      D = await getJSON("/api/data"); live = true; version = D.data_version;
      try { actions = (await getJSON("/api/actions")).actions || []; } catch (_) { actions = []; }
    } catch (e) {
      live = false;
      if (!window.UNIPULSE_DATA) { try { await loadScript("../data/demo.js"); } catch (_) {} }
      D = window.UNIPULSE_DATA || null;
    }
    loadedAt = new Date();
  }
  (async function boot() {
    await load();
    if (!D || !D.problems) {
      app.innerHTML = `<div class="state"><h2>Нет данных для обзора</h2><p>Сервер не отвечает, и файл <code>web/data/demo.js</code> не найден. Запустите сервер: <code>.venv/bin/python -m unipulse.server</code> — или соберите файл: <code>.venv/bin/python scripts/build_ui_data.py</code>. Затем обновите страницу.</p></div>`;
      return;
    }
    render();
    if (live) setInterval(async () => {
      try {
        const h = await getJSON("/api/health");
        const acts = (await getJSON("/api/actions")).actions || [];
        if (h.version !== version || acts.length !== actions.length) {
          if (h.version !== version) { D = await getJSON("/api/data"); version = D.data_version; }
          actions = acts; loadedAt = new Date();
          if (document.activeElement?.id !== "q") render();
        }
      } catch (_) { /* сервер на минуту пропал — показываем последнее, что было */ }
    }, 4000);
  })();
})();

/* Заглушки бокового меню: разделы будущей версии, по клику — короткая подсказка, страница не меняется. */
document.addEventListener("click", (e) => {
  const a = e.target.closest && e.target.closest("[data-soon]");
  if (!a) return;
  e.preventDefault();
  const el = document.getElementById("soon");
  el.textContent = `«${a.querySelector(".lbl").textContent}» — раздел появится при внедрении в ЧГУ`;
  el.classList.add("on");
  clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("on"), 2400);
});
