/* UniPulse · дашборд руководства. Все цифры и подписи — из data/demo.js (выход пайплайна), ничего не дописывается от руки. */
{
  const D = window.UNIPULSE_DATA;
  // Постоянный цвет отдела (смысловой: ИТ — синий, АХЧ/тепло — оранжевый, деньги — зелёный); цветными рисуются только отделы главных проблем
  const COLORS = {
    IT: { c: "#3d5afe", ink: "#2a3fd1", tint: "#eef1ff" }, AHCH: { c: "#ff9f1c", ink: "#8f5200", tint: "#fff3e0" },
    FIN: { c: "#0ca678", ink: "#08795a", tint: "#e3f7ef" }, LIB: { c: "#9b5de5", ink: "#6a31b5", tint: "#f3ecfd" },
    DORM: { c: "#e64980", ink: "#a61e4d", tint: "#fdebf2" }, UMU: { c: "#15aabf", ink: "#0b7285", tint: "#e3f8fb" },
    DEK: { c: "#7950f2", ink: "#5f3dc4", tint: "#efeafe" }, FOOD: { c: "#f08c00", ink: "#8f5200", tint: "#fff3e0" },
    SEC: { c: "#495057", ink: "#343a40", tint: "#eef0f3" },
  };
  const OTHER = "#d5d8e3";
  const SHORT = { IT: "ИТ-служба", AHCH: "АХЧ", UMU: "Учебно-методическое", DEK: "Деканаты", FIN: "Бухгалтерия",
    DORM: "Общежития", FOOD: "Комбинат питания", LIB: "Библиотека", SEC: "Безопасность", UNKNOWN: "Не определено" };
  const QUEUE = "queue.html";

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const plural = (n, a, b, c) => { const x = n % 10, y = n % 100; return x === 1 && y !== 11 ? a : x >= 2 && x <= 4 && (y < 12 || y > 14) ? b : c; };
  const nA = (n) => `${n} ${plural(n, "обращение", "обращения", "обращений")}`;
  const nI = (n) => `${n} ${plural(n, "инцидент", "инцидента", "инцидентов")}`;
  const pad = (x) => String(x).padStart(2, "0");
  const toDate = (s) => new Date(String(s).replace(" ", "T"));
  const dm = (d) => `${pad(d.getDate())}.${pad(d.getMonth() + 1)}`;
  const span = (a, b) => { const s = toDate(a), e = toDate(b || a); return dm(s) === dm(e) ? dm(s) : `${dm(s)}–${dm(e)}`; };
  const days = (a, b) => Math.max(1, Math.round((toDate(b) - toDate(a)) / 864e5) + 1);
  const shortPlace = (p, building) => (building && p.startsWith(building + ", ") ? p.slice(building.length + 2) : p);
  const inPlace = (b) => b.replace(/^Корпус (\d+)/, "в корпусе $1").replace(/^Общежитие (№\d+)/, "в общежитии $1").replace(/^Библиотека/, "в библиотеке");
  const groupOf = (p) => (p.incidents.find((i) => i.repeat) || p.incidents[p.incidents.length - 1] || { gid: p.groups[0] }).gid;

  // --- Отделы главных проблем получают цвет, остальные — серые -------------------------------
  const problems = D.problems;
  const hot = [];
  for (const p of problems) { if (!hot.includes(p.department_id)) hot.push(p.department_id); if (hot.length === 4) break; }
  const colorOf = (dep) => (hot.includes(dep) ? COLORS[dep] || COLORS.SEC : null);

  // --- Недели ---------------------------------------------------------------------------------
  const dates = D.appeals.map((a) => toDate(a.date)).filter((d) => !isNaN(d));
  const first = new Date(Math.min(...dates)); first.setHours(0, 0, 0, 0);
  first.setDate(first.getDate() - ((first.getDay() + 6) % 7));
  const last = new Date(Math.max(...dates));
  const weekOf = (d) => Math.floor((d - first) / (7 * 864e5));
  const nW = weekOf(last) + 1;
  const weeks = Array.from({ length: nW }, (_, k) => ({ k, start: new Date(first.getTime() + k * 7 * 864e5), by: {}, total: 0 }));
  for (const a of D.appeals) {
    const w = weeks[weekOf(toDate(a.date))]; if (!w) continue;
    const dep = a.route.department_id; w.by[dep] = (w.by[dep] || 0) + 1; w.total++;
  }
  const maxW = Math.max(...weeks.map((w) => w.total));

  // --- Шапка и главное ------------------------------------------------------------------------
  document.getElementById("period").textContent = `${dm(first > dates[0] ? first : new Date(Math.min(...dates)))} – ${dm(last)}.${last.getFullYear()}`;
  const top = problems[0];
  const [topic, building] = top.label.split(" · ");
  const head = `${topic}${building ? " " + inPlace(building) : ""}: ${nA(top.size)} за ${days(top.period[0], top.period[1])} ${plural(days(top.period[0], top.period[1]), "день", "дня", "дней")}` +
    (top.n_incidents > 1 ? `, ${nI(top.n_incidents)}` : "") + (top.repeat ? " — и после ремонта сбой вернулся" : "");
  document.getElementById("headline").textContent = head;
  const share = Math.round((D.meta.n_in_problems / D.meta.n_appeals) * 100);
  document.getElementById("kpis").innerHTML = `
    <div class="kpi"><b>${D.meta.n_appeals}</b><span>обращений</span></div>
    <div class="kpi"><b>${D.meta.n_problems}</b><span>${plural(D.meta.n_problems, "проблема", "проблемы", "проблем")}</span></div>
    <div class="kpi accent"><b>${share}%</b><span>связаны в группы</span></div>`;

  // --- Легенда и график -----------------------------------------------------------------------
  document.getElementById("legend").innerHTML = hot.map((d) => `<span><i style="background:${colorOf(d).c}"></i>${esc(SHORT[d])}</span>`).join("") +
    `<span><i style="background:${OTHER}"></i>Остальные отделы</span><span class="unit">обращений в неделю</span>`;
  const chart = document.getElementById("chart");
  const H = 200; // высота самой высокой колонки, px
  chart.innerHTML = weeks.map((w) => {
    const other = w.total - hot.reduce((s, d) => s + (w.by[d] || 0), 0);
    const segs = [[OTHER, other], ...[...hot].reverse().map((d) => [colorOf(d).c, w.by[d] || 0])]
      .filter(([, v]) => v).map(([c, v], i) => `<div style="height:${(v / maxW) * H}px;background:${c};animation-delay:${w.k * 25 + i * 20}ms"></div>`).join("");
    return `<div class="col" data-w="${w.k}"><span class="n">${w.total || ""}</span><div class="stack">${segs}</div><span class="d">${w.k % 2 === 0 ? dm(w.start) : ""}</span></div>`;
  }).join("") + `<div class="tip" id="tip" role="status"></div>`;

  // Подписи всплесков: четыре главные проблемы, на неделе их пика
  const notes = problems.slice(0, 4).map((p) => {
    const cnt = {}; for (const id of p.appeal_ids) { const a = D.appeals.find((x) => x.id === id); const k = weekOf(toDate(a.date)); cnt[k] = (cnt[k] || 0) + 1; }
    const peak = +Object.entries(cnt).sort((a, b) => b[1] - a[1])[0][0];
    const col = colorOf(p.department_id) || { ink: "#3a3f55", tint: "#eef0f6" };
    return { p, peak, col };
  }).sort((a, b) => a.peak - b.peak);
  for (const n of notes) {
    const a = document.createElement("a");
    a.className = "note"; a.href = `${QUEUE}#${encodeURIComponent(groupOf(n.p))}`;
    a.style.cssText = `background:${n.col.tint};color:${n.col.ink}`;
    a.textContent = `${n.p.label} · ${n.p.size}`;
    a.title = `${n.p.title} — открыть в очереди`;
    chart.appendChild(a); n.el = a;
  }
  function placeNotes() {
    const cw = chart.clientWidth, rowsEnd = [-1e9, -1e9, -1e9];
    for (const n of notes) {
      const w = n.el.offsetWidth, cx = ((n.peak + 0.5) / nW) * cw;
      let x = Math.min(Math.max(cx - w / 2, 0), cw - w);
      let r = rowsEnd.findIndex((end) => x > end + 8); if (r < 0) r = rowsEnd.indexOf(Math.min(...rowsEnd));
      rowsEnd[r] = x + w; n.el.style.left = `${x}px`; n.el.style.top = `${r * 28}px`;
    }
  }
  placeNotes(); new ResizeObserver(placeNotes).observe(chart);

  const tip = document.getElementById("tip");
  chart.addEventListener("mouseover", (e) => {
    const col = e.target.closest(".col"); if (!col) { tip.classList.remove("on"); return; }
    const w = weeks[+col.dataset.w];
    const end = new Date(w.start.getTime() + 6 * 864e5);
    const rows = Object.entries(w.by).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([d, v]) => `<span>${esc(SHORT[d])}<b style="display:inline;font-size:inherit;margin:0">${v}</b></span>`).join("");
    tip.innerHTML = `<b>${dm(w.start)}–${dm(end)} · ${nA(w.total)}</b>${rows || "<span>обращений нет</span>"}`;
    const x = col.offsetLeft + col.offsetWidth / 2, tw = 200;
    tip.style.left = `${Math.min(Math.max(x - tw / 2, 0), chart.clientWidth - tw)}px`; tip.style.top = `0px`; tip.style.width = `${tw}px`;
    tip.classList.add("on");
    chart.querySelectorAll(".col").forEach((c) => c.classList.toggle("dim", c !== col));
  });
  chart.addEventListener("mouseleave", () => { tip.classList.remove("on"); chart.querySelectorAll(".col").forEach((c) => c.classList.remove("dim")); });

  // --- Карточка повтора (или главной проблемы) ------------------------------------------------
  const fp = problems.find((p) => p.repeat) || top;
  const incs = [...fp.incidents].sort((a, b) => String(a.start).localeCompare(String(b.start)));
  const lastInc = incs[incs.length - 1];
  const where = lastInc ? lastInc.places.map((p) => shortPlace(p, fp.building)).join(", ") : "";
  document.getElementById("focus").innerHTML = `
    <div class="k">${fp.repeat ? "Повтор после починки" : "Главная проблема"} · ${esc(SHORT[fp.department_id])}</div>
    <h2>${esc(fp.building || fp.label)}${where ? ", " + esc(where) : ""}: ${fp.repeat ? "сбой вернулся " + dm(toDate(lastInc.start)) : esc(fp.title)}</h2>
    <div class="timeline">${incs.map((i) => `<div class="${i === lastInc && fp.repeat ? "now" : ""}"><span class="t">${span(i.start, i.end)}</span>${esc(i.places.map((p) => shortPlace(p, fp.building)).join(", ") || "место не указано")} · ${nA(i.n)}${i.repeat ? " · «опять», «уже чинили»" : ""}</div>`).join("")}</div>
    <div class="rec">${fp.repeat ? "<b>Рекомендация.</b> Сбой вернулся после ремонта: искать причину глубже, чем в прошлый раз." : "<b>Рекомендация.</b>"}${fp.regulation ? ` Срок по ${esc(fp.regulation.id)}: ${esc(fp.regulation.sla.toLowerCase())}.` : ""}
      ${fp.precedent ? `<div class="prec">Похожий закрытый случай: ${esc(fp.precedent.id)} · ${esc(fp.precedent.title.toLowerCase())}, решён за ${esc(fp.precedent.days)} дн.</div>` : ""}</div>
    <a class="cta" href="${QUEUE}#${encodeURIComponent(groupOf(fp))}">Открыть в очереди ИТ</a>`;
  document.querySelector("#focus .cta").textContent = "Открыть группу в очереди";

  // --- Что решать первым ----------------------------------------------------------------------
  const topN = problems.slice(0, 6), maxP = topN[0].priority;
  document.getElementById("ptable").innerHTML = `<thead><tr><th>№</th><th>Проблема</th><th>Отдел</th><th>Масштаб</th><th>Приоритет</th></tr></thead><tbody>` +
    topN.map((p, i) => {
      const col = colorOf(p.department_id) || { c: "#b9bdcf" };
      const sc = p.n_incidents > 1 ? `${p.size} обр. · ${nI(p.n_incidents)}` : `${p.size} обр. · ${span(p.period[0], p.period[1])}`;
      return `<tr class="link-row" data-href="${QUEUE}#${encodeURIComponent(groupOf(p))}" tabindex="0">
        <td class="no">${i + 1}</td>
        <td class="t"><b>${esc(p.label)}${p.repeat ? '<span class="rep">повтор</span>' : ""}</b><small>«${esc(p.title)}»</small></td>
        <td class="dep"><i style="background:${col.c}"></i>${esc(SHORT[p.department_id])}</td>
        <td class="sc">${sc}</td>
        <td style="width:110px"><span class="bar" style="width:${Math.max(4, (p.priority / maxP) * 96)}px;background:${col.c}" title="приоритет ${p.priority}"></span></td></tr>`;
    }).join("") + "</tbody>";
  document.getElementById("allp").textContent = `Все ${D.meta.n_problems} ${plural(D.meta.n_problems, "проблема", "проблемы", "проблем")}`;
  const go = (e) => { const tr = e.target.closest("tr[data-href]"); if (tr && (e.type === "click" || e.key === "Enter")) location.href = tr.dataset.href; };
  document.getElementById("ptable").addEventListener("click", go);
  document.getElementById("ptable").addEventListener("keydown", go);

  // --- Нагрузка по отделам --------------------------------------------------------------------
  const byDep = {}; for (const a of D.appeals) byDep[a.route.department_id] = (byDep[a.route.department_id] || 0) + 1;
  const deps = Object.entries(byDep).filter(([d]) => d !== "UNKNOWN").sort((a, b) => b[1] - a[1]);
  const maxD = deps[0][1];
  const shown = deps.slice(0, 6), rest = deps.slice(6);
  document.getElementById("load").innerHTML = shown.map(([d, n]) =>
    `<div class="lrow"><div><span>${esc(SHORT[d])}</span><b>${n}</b></div><div class="track"><div style="width:${(n / maxD) * 100}%;background:${(colorOf(d) || { c: "#b9bdcf" }).c}"></div></div></div>`).join("") +
    `<div class="foot">Ещё ${rest.length} ${plural(rest.length, "отдел", "отдела", "отделов")} · ${nA(rest.reduce((s, [, n]) => s + n, 0))}${byDep.UNKNOWN ? ` · ${byDep.UNKNOWN} не определены` : ""}</div>`;

  document.getElementById("note").textContent = `Демо-данные: ${D.meta.n_appeals} синтетических обращений, только маскированный текст. Связи — гипотезы с обоснованием, подтверждает человек. Короткие названия собраны из ключевых слов справочника отделов.`;

  // --- Экспорт проблем ------------------------------------------------------------------------
  document.getElementById("export").addEventListener("click", () => {
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const rows = [["problem_id", "label", "department", "size", "incidents", "places", "period", "repeat", "priority", "appeal_ids", "recommendation"].join(",")]
      .concat(problems.map((p) => [p.problem_id, p.label, SHORT[p.department_id], p.size, p.n_incidents, p.places.join("; "), p.period?.join(" – "), p.repeat ? "да" : "", p.priority, p.appeal_ids.join(" "), p.recommendation].map(q).join(",")));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["﻿" + rows.join("\n")], { type: "text/csv;charset=utf-8" }));
    a.download = "unipulse_problems.csv"; document.body.appendChild(a); a.click(); a.remove();
  });
}
