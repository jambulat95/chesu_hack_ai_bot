/* UniPulse · Пульс — расчёт фактов и общие элементы экрана руководства.
   Всё считается из window.UNIPULSE_DATA (web/data/demo.js). Ничего не выдумывается:
   каждое число собирается из дат и ID обращений. */
(function () {
  "use strict";
  const DAY = 864e5;
  const SEM_START = new Date("2026-09-01T00:00:00");

  const SHORT = {
    IT: "ИТ-служба", AHCH: "АХЧ", UMU: "Учебно-методическое упр.", DEK: "Деканаты",
    FIN: "Бухгалтерия", DORM: "Общежития", FOOD: "Комбинат питания", LIB: "Библиотека",
    SEC: "Служба безопасности", UNKNOWN: "Не определено",
  };
  const ICONS = {
    download: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/></svg>',
    repeat: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/></svg>',
    split: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M16 3h5v5"/><path d="M8 3H3v5"/><path d="M12 22v-8.3a4 4 0 0 0-1.172-2.872L3 3"/><path d="m15 9 6-6"/></svg>',
    alert: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>',
    arrow: '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg>',
  };

  const parse = (s) => new Date(String(s).replace(" ", "T"));
  const pad = (n) => String(n).padStart(2, "0");
  const dm = (d) => `${pad(d.getDate())}.${pad(d.getMonth() + 1)}`;
  const MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
  const dlong = (d) => `${d.getDate()} ${MONTHS[d.getMonth()]}`;
  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100, b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b > 1 && b < 5) return few;
    if (b === 1) return one;
    return many;
  }
  const appealsW = (n) => `${n} ${plural(n, "обращение", "обращения", "обращений")}`;
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function splitLabel(label) {
    const i = label.lastIndexOf(" — ");
    return i > 0 ? { what: label.slice(0, i), where: label.slice(i + 3) } : { what: label, where: "" };
  }
  const mondayOf = (d) => { const x = new Date(d.getFullYear(), d.getMonth(), d.getDate()); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; };

  function compute(D, key) {
    const now = parse(D.meta.last_appeal);
    const end = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1); // конец дня последнего обращения
    let from, prevFrom, label;
    if (key === "7") { from = new Date(end - 7 * DAY); prevFrom = new Date(from - 7 * DAY); label = "7 дней"; }
    else if (key === "30") { from = new Date(end - 30 * DAY); prevFrom = new Date(from - 30 * DAY); label = "30 дней"; }
    else { from = SEM_START; prevFrom = null; label = "семестр"; }
    const inWin = (d) => d >= from && d < end;
    const inPrev = (d) => prevFrom && d >= prevFrom && d < from;

    const byId = new Map();
    D.appeals.forEach((a) => { a._d = parse(a.date); byId.set(a.id, a); });
    const appealsIn = D.appeals.filter((a) => inWin(a._d));
    const prevCount = prevFrom ? D.appeals.filter((a) => inPrev(a._d)).length : null;

    // недели семестра (весь семестр всегда — контекст; окно подсвечивается)
    const w0 = mondayOf(SEM_START), wl = mondayOf(now);
    const weeks = [];
    for (let t = new Date(w0); t <= wl; t = new Date(t.getTime() + 7 * DAY)) {
      weeks.push({ start: new Date(t), end: new Date(t.getTime() + 7 * DAY), n: 0, ids: [], byProblem: {} });
    }
    const weekIdx = (d) => Math.floor((mondayOf(d) - w0) / (7 * DAY) + 0.01);
    D.appeals.forEach((a) => {
      const w = weeks[weekIdx(a._d)]; if (!w) return;
      w.n++; w.ids.push(a.id);
      if (a.problem_id) w.byProblem[a.problem_id] = (w.byProblem[a.problem_id] || 0) + 1;
    });
    const last = weeks[weeks.length - 1];
    last.partial = now < new Date(last.end - DAY); // неделя идёт

    // проблемы в окне
    const problems = D.problems.map((p) => {
      const ids = p.appeal_ids.filter((id) => { const a = byId.get(id); return a && inWin(a._d); });
      if (!ids.length) return null;
      const dates = ids.map((id) => byId.get(id)._d).sort((a, b) => a - b);
      const all = p.appeal_ids.map((id) => byId.get(id)._d).filter(Boolean).sort((a, b) => a - b);
      const weekly = weeks.map(() => 0);
      p.appeal_ids.forEach((id) => { const a = byId.get(id); if (a) { const i = weekIdx(a._d); if (weekly[i] != null) weekly[i]++; } });
      const det = p.priority_detail || {};
      const score = ids.length * (0.5 + (det.freshness ?? 0)) * (det.coverage ?? 1) * (det.repeat ?? 1);
      const incidents = (p.incidents || []).filter((i) => inWin(parse(i.start)) || inWin(parse(i.end)));
      return Object.assign({}, p, {
        ids, n: ids.length, first: dates[0], last: dates[dates.length - 1],
        firstAll: all[0], lastAll: all[all.length - 1], weekly, score,
        incidentsIn: incidents, nInc: incidents.length,
        lbl: splitLabel(p.label), dept: SHORT[p.department_id] || p.department_name,
        repeatIn: !!p.repeat_after_fix && incidents.some((i) => i.repeat),
      });
    }).filter(Boolean).sort((a, b) => b.score - a.score || b.n - a.n);

    // всплески: две самые большие недели, подписаны проблемой, давшей больше всего обращений
    const pById = new Map(D.problems.map((p) => [p.problem_id, p]));
    const spikes = weeks.map((w, i) => ({ w, i })).filter((x) => !x.w.partial)
      .sort((a, b) => b.w.n - a.w.n)
      .filter((x, k, arr) => !arr.slice(0, k).some((y) => Math.abs(y.i - x.i) < 4)) // соседние недели — один всплеск
      .slice(0, 2).map(({ w, i }) => {
        const top = Object.entries(w.byProblem).sort((a, b) => b[1] - a[1])[0];
        const p = top && pById.get(top[0]);
        return { i, week: w, problem: p ? { id: p.problem_id, what: splitLabel(p.label).what, where: splitLabel(p.label).where, n: top[1] } : null };
      });
    weeks.forEach((w, i) => { w.inWindow = w.end > from && w.start < end; w.i = i; });

    // нагрузка отделов в окне
    const deptMap = {};
    appealsIn.forEach((a) => { const k = a.route?.department_id || "UNKNOWN"; (deptMap[k] = deptMap[k] || []).push(a.id); });
    const depts = Object.entries(deptMap).map(([id, ids]) => ({ id, name: SHORT[id] || id, n: ids.length, ids }))
      .sort((a, b) => (a.id === "UNKNOWN") - (b.id === "UNKNOWN") || b.n - a.n);

    const inProblems = appealsIn.filter((a) => a.problem_id).length;
    const repeats = problems.filter((p) => p.repeat_after_fix && p.incidentsIn.some((i) => i.repeat));

    // «почему НЕ объединили»: сначала у главной проблемы, иначе у любой
    const trust = [];
    const pool = (problems[0] ? [problems[0]] : []).concat(D.problems);
    for (const kind of ["другое здание", "то же место, другая суть"]) {
      for (const p of pool) {
        const w = (p.why_not || []).find((x) => x.kind === kind);
        if (w) { trust.push(Object.assign({ owner: p.problem_id, ownerLabel: p.label, ownerQuote: p.quotes?.[0] }, w)); break; }
      }
    }

    return {
      key, label, from, end, now, prevFrom,
      rangeText: `${dm(from)}–${dm(now)}.${now.getFullYear()}`,
      appealsIn, n: appealsIn.length, prevCount,
      delta: prevCount ? Math.round(((appealsIn.length - prevCount) / prevCount) * 100) : null,
      problems, inProblems, share: appealsIn.length ? Math.round((inProblems / appealsIn.length) * 100) : 0,
      repeats, weeks, spikes, depts, trust,
      unknown: deptMap.UNKNOWN ? deptMap.UNKNOWN.length : 0,
      possiblyRelated: D.meta.n_possibly_related || 0,
    };
  }

  /* Вывод одной фразой — шаблоном из фактов главной проблемы */
  function headline(S) {
    const p = S.problems[0];
    if (!p) return null;
    const place = p.lbl.where ? p.lbl.where : "место не указано";
    const span = Math.max(1, Math.round((p.last - p.first) / DAY));
    const inc = p.nInc ? `, ${p.nInc} ${plural(p.nInc, "инцидент", "инцидента", "инцидентов")}` : "";
    const rep = p.repeat_after_fix && p.incidentsIn.some((i) => i.repeat)
      ? { yes: true, text: `повтор после починки: ${p.repeat_after_fix.places.join(", ").replace(/^Корпус \d+, /, "")} — снова через ${p.repeat_after_fix.gap_days} дн.` }
      : { yes: false, text: "не повтор" };
    return { quiet: p.n < 3, p, what: p.lbl.what, place, n: p.n, span, inc, dept: p.dept, deptFull: p.department_name, rep };
  }

  /* мини-гистограмма по неделям (SVG) */
  function miniBars(weekly, opts = {}) {
    const w = opts.w || 90, h = opts.h || 20, n = weekly.length, gap = 1.5;
    const max = Math.max(1, ...weekly), bw = (w - gap * (n - 1)) / n;
    const bars = weekly.map((v, i) => {
      const bh = v ? Math.max(2, (v / max) * h) : 1;
      return `<rect x="${(i * (bw + gap)).toFixed(1)}" y="${(h - bh).toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="1" fill="${v ? (opts.color || "var(--accent)") : "var(--n-100)"}"/>`;
    }).join("");
    return `<svg class="mini" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true">${bars}</svg>`;
  }

  /* недельный график: столбики, окно подсвечено, всплески подписаны на графике */
  function weekChart(S, opts = {}) {
    const W = opts.w || 640, H = opts.h || 180, padT = opts.padT ?? 34, padB = 22, padL = opts.padL ?? 0, padR = opts.padR ?? 0;
    const n = S.weeks.length, gap = opts.gap ?? 4;
    const bw = (W - padL - padR - gap * (n - 1)) / n;
    const max = Math.max(...S.weeks.map((w) => w.n));
    const y = (v) => H - padB - (v / max) * (H - padT - padB);
    const hi = opts.highlight; // problem_id главной проблемы — её доля в столбике акцентом
    let out = "";
    S.weeks.forEach((w, i) => {
      const x = padL + i * (bw + gap);
      const yy = y(w.n), full = H - padB - yy;
      const part = hi ? (w.byProblem[hi] || 0) : 0;
      const ph = (part / max) * (H - padT - padB);
      const base = w.inWindow ? "var(--n-300)" : "var(--n-200)";
      const ids = w.ids.slice(0, 8).join(", ") + (w.ids.length > 8 ? ` … ещё ${w.ids.length - 8}` : "");
      out += `<g class="wk" data-tip-title="Неделя с ${dm(w.start)}: ${appealsW(w.n)}${w.partial ? " (неделя идёт)" : ""}" data-tip-ids="${ids}">`;
      out += `<rect x="${x.toFixed(1)}" y="${padT - 6}" width="${bw.toFixed(1)}" height="${H - padB - padT + 6}" fill="transparent"/>`;
      out += `<rect x="${x.toFixed(1)}" y="${yy.toFixed(1)}" width="${bw.toFixed(1)}" height="${full.toFixed(1)}" rx="2" fill="${base}" ${w.partial ? 'fill-opacity="0.45" stroke="var(--n-400)" stroke-dasharray="3 2"' : ""}/>`;
      if (ph > 0) out += `<rect x="${x.toFixed(1)}" y="${(H - padB - ph).toFixed(1)}" width="${bw.toFixed(1)}" height="${ph.toFixed(1)}" rx="2" fill="var(--accent)"/>`;
      out += `</g>`;
      if (i % (opts.labelEvery || 2) === 0 || i === n - 1)
        out += `<text x="${(i === 0 ? x : i === n - 1 ? x + bw : x + bw / 2).toFixed(1)}" y="${H - 6}" text-anchor="${i === 0 ? "start" : i === n - 1 ? "end" : "middle"}" class="ax">${w.partial ? "идёт" : dm(w.start)}</text>`;
    });
    (opts.spikes === false ? [] : S.spikes).forEach((s) => {
      if (!s.problem) return;
      const x = padL + s.i * (bw + gap) + bw / 2, yy = y(s.week.n);
      const anchor = s.i > n * 0.6 ? "end" : "start";
      const tx = anchor === "end" ? x + bw / 2 : x - bw / 2;
      out += `<line x1="${x}" x2="${x}" y1="${yy - 4}" y2="${yy - 12}" stroke="var(--n-500)"/>`;
      out += `<text x="${tx}" y="${yy - 16}" text-anchor="${anchor}" class="spk"><tspan class="spk-n">${s.week.n}</tspan> · ${esc(s.problem.what.slice(0, opts.spikeChars || 34))}${s.problem.what.length > (opts.spikeChars || 34) ? "…" : ""}${s.problem.where ? ", " + esc(s.problem.where) : ""}</text>`;
    });
    return `<svg class="wchart" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Обращения по неделям семестра">${out}</svg>`;
  }

  /* тултип: любой элемент с data-tip-title / data-tip-ids */
  function initTips() {
    const tip = document.createElement("div"); tip.className = "tip"; document.body.appendChild(tip);
    document.addEventListener("pointerover", (e) => {
      const el = e.target.closest("[data-tip-title],[data-tip-ids]"); if (!el) return;
      tip.innerHTML = (el.dataset.tipTitle ? `<b>${esc(el.dataset.tipTitle)}</b>` : "") + (el.dataset.tipIds ? `<span class="id">${esc(el.dataset.tipIds)}</span>` : "");
      tip.classList.add("on");
    });
    document.addEventListener("pointermove", (e) => {
      if (!tip.classList.contains("on")) return;
      const x = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8), y = e.clientY + 16 + tip.offsetHeight > innerHeight ? e.clientY - tip.offsetHeight - 10 : e.clientY + 16;
      tip.style.left = x + "px"; tip.style.top = y + "px";
    });
    document.addEventListener("pointerout", (e) => { if (e.target.closest("[data-tip-title],[data-tip-ids]") && !e.relatedTarget?.closest?.("[data-tip-title],[data-tip-ids]")) tip.classList.remove("on"); });
  }
  const idsTip = (ids, k = 10) => ids.slice(0, k).join(", ") + (ids.length > k ? ` … ещё ${ids.length - k}` : "");

  /* экспорт CSV проблем текущего периода */
  function exportCSV(S) {
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const rows = [["problem_id", "проблема", "место", "отдел", "обращений_за_период", "инцидентов", "впервые", "последнее", "повтор_после_починки", "порядок_балл", "appeal_ids"]];
    S.problems.forEach((p) => rows.push([p.problem_id, p.lbl.what, p.lbl.where, p.department_name, p.n, p.nInc, p.first.toISOString().slice(0, 10), p.last.toISOString().slice(0, 10), p.repeat_after_fix ? "да" : "нет", p.score.toFixed(1), p.ids.join(" ")]));
    const blob = new Blob(["﻿" + rows.map((r) => r.map(q).join(";")).join("\n")], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob);
    a.download = `unipulse_problems_${S.key}_${S.now.toISOString().slice(0, 10)}.csv`; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  /* каркас: период в URL-хэше, перерисовка, состояния загрузки и ошибки */
  /* данные: живой сервер (/api/data) → иначе web/data/demo.js; версия сверяется раз в 4 с */
  function loadScript(src) {
    return new Promise((ok, fail) => { const el = document.createElement("script"); el.src = src; el.onload = ok; el.onerror = fail; document.head.appendChild(el); });
  }
  async function getJSON(url) {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }
  async function loadData() {
    try { const d = await getJSON("/api/data"); return { D: d, live: true, version: d.data_version }; }
    catch (e) {
      if (!window.UNIPULSE_DATA) { try { await loadScript("../../data/demo.js"); } catch (_) {} }
      return { D: window.UNIPULSE_DATA || null, live: false, version: null };
    }
  }

  async function boot(render) {
    initTips();
    const root = document.getElementById("app");
    const src = document.getElementById("source");
    let { D, live, version } = await loadData();
    if (!D || !D.problems) {
      root.innerHTML = `<div class="state"><h2>Нет данных для Пульса</h2><p>Сервер не отвечает, и файл <code>web/data/demo.js</code> не найден. Запустите сервер: <code>.venv/bin/python -m unipulse.server</code> — или соберите файл: <code>.venv/bin/python scripts/build_ui_data.py</code>. Затем обновите страницу.</p></div>`;
      return;
    }
    let key = (location.hash.match(/p=(7|30|sem)/) || [])[1] || "30";
    const draw = () => {
      const S = compute(D, key);
      render(root, S, D);
      document.querySelectorAll(".period button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.p === key)));
      document.querySelectorAll("[data-range]").forEach((el) => (el.textContent = S.rangeText));
      if (src) src.textContent = live ? `данные сервера · обновлено ${new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}` : "демо-файл, без сервера";
      const ex = document.getElementById("export"); if (ex) ex.onclick = () => exportCSV(S);
    };
    document.addEventListener("click", (e) => {
      const b = e.target.closest(".period button"); if (!b) return;
      key = b.dataset.p; history.replaceState(null, "", "#p=" + key); draw();
    });
    UI.redraw = draw;
    draw();
    if (live) setInterval(async () => {
      try {
        const h = await getJSON("/api/health");
        if (h.version !== version) { const d = await getJSON("/api/data"); D = d; version = d.data_version; draw(); }
      } catch (_) { /* сервер на минуту пропал — показываем последнее, что было */ }
    }, 4000);
  }

  /* повтор словами — без утверждения «починили», только факты пайплайна */
  function repeatText(p) {
    const r = p.repeat_after_fix; if (!r) return "";
    const room = r.places.join(", ").replace(/^Корпус \d+, /, "");
    return `в ${room} уже был инцидент ${r.repeat_of} (${dm(parse(r.earlier_start))}), а через ${r.gap_days} дн. там снова жалуются: «снова», «опять» в ${r.marker_ids.join(", ")}`;
  }
  const dateRange = (a, b) => (dm(a) === dm(b) ? dm(a) : `${dm(a)}–${dm(b)}`);

  /* хронология повтора: инциденты проблемы на оси дней, дуга «снова через N дн.» */
  function repeatStrip(p, opts = {}) {
    const r = p.repeat_after_fix; if (!r) return "";
    const inc = p.incidents || [];
    const t0 = parse(inc[0].start), t1 = parse(inc[inc.length - 1].end);
    const W = opts.w || 560, H = 120, L = 34, R = 34;
    const x = (d) => L + ((d - t0) / Math.max(DAY, t1 - t0)) * (W - L - R);
    const maxN = Math.max(...inc.map((i) => i.n));
    let s = `<line x1="${L}" x2="${W - R}" y1="64" y2="64" stroke="var(--n-300)"/>`;
    const from = inc.find((i) => i.gid === r.repeat_of), to = inc.find((i) => i.gid === r.incident_id);
    if (from && to) {
      const a = x(parse(from.start)), b = x(parse(to.start)), m = (a + b) / 2;
      s += `<path d="M${a} 56 Q ${m} 14 ${b} 56" fill="none" stroke="var(--warn)" stroke-width="1.5" stroke-dasharray="4 3"/>`;
      s += `<text x="${m}" y="28" text-anchor="middle" class="rep-lbl">снова через ${r.gap_days} дн. · ${esc(r.places.join(", ").replace(/^Корпус \d+, /, ""))}</text>`;
    }
    inc.forEach((i) => {
      const cx = x(parse(i.start)), rad = 5 + (i.n / maxN) * 7;
      const room = (i.places.find((pl) => /ауд\./.test(pl)) || i.places[0] || "").replace(/^Корпус \d+, /, "");
      const isRep = i.gid === r.incident_id, isSrc = i.gid === r.repeat_of;
      s += `<g data-tip-title="${i.gid}: ${appealsW(i.n)}, ${dm(parse(i.start))}" data-tip-ids="${esc(room)}">`;
      s += `<circle cx="${cx}" cy="64" r="${rad}" fill="${isRep ? "var(--warn-soft)" : isSrc ? "var(--n-100)" : "var(--surface)"}" stroke="${isRep ? "var(--warn)" : "var(--n-500)"}" stroke-width="1.5"/>`;
      s += `<text x="${cx}" y="68" text-anchor="middle" class="inc-n">${i.n}</text>`;
      s += `<text x="${cx}" y="${64 + rad + 16}" text-anchor="middle" class="inc-d">${dm(parse(i.start))}</text>`;
      s += `<text x="${cx}" y="${64 + rad + 30}" text-anchor="middle" class="inc-p">${esc(room)}</text></g>`;
    });
    return `<div class="rstrip-wrap"><svg class="rstrip" viewBox="0 0 ${W} ${H + 10}" width="100%" role="img" aria-label="Хронология инцидентов ${p.problem_id}">${s}</svg></div>`;
  }

  /* раскрытие проблемы на месте: ID, цитаты, рекомендация, основания */
  const UI = { open: null, select: false, inline: true, onOpen: null, reg: { sort: "score", all: false }, redraw: () => {} };
  function problemDetail(q) {
    const recs = String(q.recommendation || "").split(/(?<=\.)\s+(?=[А-ЯA-Z])/).filter((x) => x && !/^Ответственный отдел/.test(x));
    return `<div class="pd">
      <div class="pd-col"><h4>Что пишут студенты</h4><ul class="pd-q">${(q.quotes || []).slice(0, 3).map((x) => `<li><q>${esc(x.text)}</q><span class="src"><span class="id">${esc(x.id)}</span> · ${esc(x.place || "место не указано")}</span></li>`).join("")}</ul></div>
      <div class="pd-col"><h4>Что предлагает система</h4>${recs.length ? `<ol class="pd-r">${recs.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>` : `<p class="empty-note">Регламента и похожих случаев не нашлось — решает отдел.</p>`}</div>
      <div class="pd-col"><h4>Почему вместе</h4><ul class="pd-w">${(q.why_merged || []).slice(0, 4).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
      <div class="pd-col pd-ids"><h4>Обращения за период · ${q.ids.length}</h4><p class="id">${q.ids.map(esc).join(", ")}</p></div>
    </div>`;
  }
  function toggle(id, el) { UI.open = UI.select ? id : UI.open === id ? null : id; UI.redraw(); if (UI.onOpen) UI.onOpen(id, el); }
  document.addEventListener("click", (e) => {
    if (e.target.closest(".pd")) return;
    const t = e.target.closest("[data-open]"); if (t) toggle(t.dataset.open, t);
  });
  document.addEventListener("keydown", (e) => {
    const t = e.target.closest && e.target.closest("[data-open]");
    if (t && t.tagName !== "BUTTON" && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); toggle(t.dataset.open, t); setTimeout(() => { const n = document.querySelector(`[data-open="${t.dataset.open}"]`); n && n.focus(); }); }
  });

  /* полный реестр: таблица с сортировкой */
  function registry(S, state = {}) {
    const sort = state.sort || "score", all = state.all;
    const rows = S.problems.slice().sort((a, b) =>
      sort === "n" ? b.n - a.n || b.score - a.score : sort === "last" ? b.last - a.last : b.score - a.score);
    const shown = all ? rows : rows.slice(0, 10);
    const th = (k, t, cls = "") => `<th class="${cls}"><button data-sort="${k}" aria-pressed="${sort === k}">${t}${sort === k ? " ↓" : ""}</button></th>`;
    const body = shown.map((p) => `<tr data-open="${esc(p.problem_id)}" tabindex="0" ${UI.select ? `aria-current="${UI.open === p.problem_id}"` : `aria-expanded="${UI.open === p.problem_id}"`} class="${UI.open === p.problem_id ? "is-open" : ""}">
      <td class="c-id"><span class="id">${p.problem_id}</span></td>
      <td class="c-what"><span class="w">${esc(p.lbl.what)}</span>${p.lbl.where ? `<span class="muted"> · ${esc(p.lbl.where)}</span>` : `<span class="muted"> · место не указано</span>`}${p.repeatIn ? ` <span class="tag tag-repeat">${ICONS.repeat}повтор</span>` : ""}</td>
      <td class="c-dept">${esc(p.dept)}</td>
      <td class="c-n num">${p.n}</td>
      <td class="c-inc num">${p.nInc || "—"}</td>
      <td class="c-mini">${miniBars(p.weekly, { w: 84, h: 16, color: "var(--n-500)" })}</td>
      <td class="c-dates num">${dateRange(p.first, p.last)}</td></tr>${UI.inline && UI.open === p.problem_id ? `<tr class="det"><td colspan="7">${problemDetail(p)}</td></tr>` : ""}`).join("");
    return `<div class="reg-wrap"><table class="reg">
      <thead><tr><th class="c-id">ID</th><th>Проблема · место</th><th class="c-dept">Отдел</th>${th("n", "Обращений", "c-n")}<th class="c-inc">Инц.</th><th class="c-mini">По неделям</th>${th("last", "Период", "c-dates")}</tr></thead>
      <tbody>${body || `<tr><td colspan="7" class="empty-note">За этот период системных проблем нет.</td></tr>`}</tbody>
      <tfoot><tr><td colspan="3">${S.problems.length} ${plural(S.problems.length, "проблема", "проблемы", "проблем")} · ${appealsW(S.inProblems)} в них</td><td colspan="4" class="reg-more">${rows.length > 10 ? `<button data-all="${all ? 0 : 1}">${all ? "Свернуть" : `Показать все ${rows.length}`}</button>` : ""} <button data-sort="score" aria-pressed="${sort === "score"}">По порядку решения</button></td></tr></tfoot>
    </table></div>`;
  }
  function bindRegistry(host, S) {
    const st = UI.reg;
    const draw = () => { host.innerHTML = registry(S, st); };
    host.onclick = (e) => {
      const s = e.target.closest("[data-sort]"); if (s) { e.stopPropagation(); st.sort = s.dataset.sort; draw(); return; }
      const a = e.target.closest("[data-all]"); if (a) { st.all = a.dataset.all === "1"; draw(); }
    };
    draw();
  }

  window.Pulse = { UI, problemDetail, repeatText, dateRange, repeatStrip, registry, bindRegistry, compute, headline, miniBars, weekChart, boot, exportCSV, plural, appealsW, esc, dm, dlong, parse, idsTip, ICONS, SHORT, DAY };
})();
