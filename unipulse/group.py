"""Группировка жалоб: проблемы (уровень карточки) → инциденты (конкретное событие).

Проход 1 (проблемы), своя агломеративная кластеризация, average linkage по косинусу:
  1а) обращения с известным зданием (корпус / общежитие / столовая / библиотека). Запрет проверяется при КАЖДОМ
      слиянии на уровне кластера: в объединённом кластере ≤ 1 известного здания. (Запрет как «расстояние = 1»
      в матрице не годится: average linkage его усредняет; single linkage склеивает цепочкой через обращение без места.)
  1б) обращения без здания — между собой (глобальные: UComplex, стипендия; и «нет интернета» без места).
Проход 2 (обращения без здания): кандидаты — кластеры с известным зданием (близкие по смыслу и времени) и свой
  кластер из 1б. Совпадение номера аудитории — довод в пользу кандидата. Приклеиваем к зданию, только если лучший
  кандидат — кластер со зданием и отрыв от второго ≥ margin → пометка «место не указано». Нет отрыва → НЕ
  приклеиваем, сохраняем candidates (в UI «возможно связано с…», в масштаб не входит).
Инциденты внутри проблемы: агломерация по времени (ближайшие сначала), запрет «≤ 1 аудитории» на уровне кластера,
  размах инцидента ≤ incident_window дней.
Группы из одного обращения — одиночные (problem_id пустой).

Живые обращения (live=True, приходят из формы студента / POST /api/appeal) НЕ участвуют в кластеризации: база
  кластеризуется ровно как без них, затем каждое живое приписывается к уже собранной проблеме (или к одиночному
  обращению базы, образуя новую проблему) по тем же правилам, что проход 2: похожесть top-k ≥ порога, запрет по
  зданию, бонус за ту же аудиторию, отрыв от второго кандидата. Иначе одно новое обращение перестраивает пограничные
  кластеры (average linkage) и счётчик проблемы на экране руководства может уменьшиться. Метки проблем считаются
  по базе — номера не прыгают.

Результат не зависит от порядка входа: все шаги — детерминированные argmax с разрывом ничьих по индексу.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

DAY_NS = 86400e9


# Порог при тексте «суть LLM. текст без места» (extract.essence_text). Подобран на dev, 14B (T13, 11.12):
# промпт v1: 0.62 → P 85.5 % (ложная склейка), плато 0.65–0.67 → P 100 %, 12/12; берём середину плато.
# промпт v3: 0.64 → P 88 %, 0.65 → 99.8 % 12/12, 0.66 → 99.6 % 11/12 — порог не подгоняем под колебания промпта.
LLM_THRESHOLD = 0.66


def params_for(llm_essence: bool) -> "Params":
    return Params(threshold=LLM_THRESHOLD) if llm_essence else Params()


@dataclass
class Params:
    threshold: float = 0.62        # проход 1: средняя похожесть для слияния (dev: устойчиво 0.60–0.63)
    attach_threshold: float = 0.60  # проход 2: минимальная похожесть к кластеру со зданием
    margin: float = 0.05           # проход 2: отрыв лучшего кандидата от второго
    room_bonus: float = 0.05       # проход 2: тот же номер аудитории в кластере-кандидате
    time_window: float = 3.0       # проход 2: кандидат должен иметь обращение в пределах N дней
    dept_penalty: float = 0.10     # штраф к похожести, если маршрутизатор отдал обращения в разные отделы
    time_penalty: float = 0.15     # мягкий штраф за разрыв во времени: −time_penalty × min(разрыв / time_scale, 1)
    time_scale: float = 30.0       # дней; жёсткого окна нет — хронические проблемы (очереди) длятся месяцами
    top_k: int = 3                 # проход 2: похожесть к кластеру = среднее top-k
    incident_window: float = 2.0   # размах инцидента, дней


@dataclass
class GroupResult:
    problem: list            # i → метка проблемы ('' = одиночное)
    incident: list           # i → метка инцидента ('' = нет)
    no_place: set            # i, приклеенные во 2-м проходе («место не указано»)
    candidates: dict         # i → [метки проблем] «возможно связано с…»
    blocked: list            # [(метка A, метка B, похожесть, причина)] — «почему НЕ объединили»
    building_of: dict        # метка проблемы → здание ('' если глобальная)
    members: dict = field(default_factory=dict)  # метка проблемы → [i]


# ---------------------------------------------------------------- агломерация с запретом


def agglomerate(S: np.ndarray, idx: list[int], keys: list[str], threshold: float):
    """Average linkage по матрице похожести S (полной, n×n) на подмножестве idx.
    keys[i] — здание ('' = неизвестно). Слияние разрешено, если в объединении ≤ 1 непустого ключа.
    Возвращает (кластеры: list[list[i]], заблокированные пары кластеров с похожестью ≥ порога)."""
    clusters = [[i] for i in idx]
    ckeys = [{keys[i]} - {""} for i in idx]
    k = len(clusters)
    if k == 0:
        return [], []
    C = S[np.ix_(idx, idx)].astype(np.float64).copy()
    np.fill_diagonal(C, -np.inf)
    alive = np.ones(k, dtype=bool)
    sizes = np.ones(k)
    while True:
        allowed = np.outer(alive, alive)
        for a in np.where(alive)[0]:
            if ckeys[a]:
                for b in np.where(alive)[0]:
                    if b != a and ckeys[b] and ckeys[a] != ckeys[b]:
                        allowed[a, b] = False
        M = np.where(allowed, C, -np.inf)
        flat = int(np.argmax(M))
        a, b = divmod(flat, k)
        if M[a, b] < threshold:
            break
        a, b = min(a, b), max(a, b)
        # Lance–Williams для average linkage
        C[a, :] = (sizes[a] * C[a, :] + sizes[b] * C[b, :]) / (sizes[a] + sizes[b])
        C[:, a] = C[a, :]
        C[a, a] = -np.inf
        C[b, :] = -np.inf
        C[:, b] = -np.inf
        sizes[a] += sizes[b]
        alive[b] = False
        clusters[a] += clusters[b]
        ckeys[a] |= ckeys[b]
    live = [j for j in range(k) if alive[j]]
    blocked = []
    for x in range(len(live)):
        for y in range(x + 1, len(live)):
            a, b = live[x], live[y]
            if ckeys[a] and ckeys[b] and ckeys[a] != ckeys[b] and C[a, b] >= threshold:
                blocked.append((sorted(clusters[a]), sorted(clusters[b]), float(C[a, b]),
                                f"разные здания: {next(iter(ckeys[a]))} и {next(iter(ckeys[b]))}"))
    return [sorted(clusters[j]) for j in live], blocked


# ---------------------------------------------------------------- инциденты


def split_incidents(members: list[int], t: np.ndarray, room_keys: list[str], window: float) -> list[list[int]]:
    """Внутри проблемы: агломерация по времени, ≤ 1 аудитории в инциденте, размах ≤ window дней."""
    groups = [[i] for i in sorted(members, key=lambda i: (t[i], i))]
    rooms = [{room_keys[g[0]]} - {""} for g in groups]
    while True:
        best = None
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                if rooms[a] and rooms[b] and rooms[a] != rooms[b]:
                    continue
                ts = [t[i] for i in groups[a] + groups[b]]
                span = max(ts) - min(ts)
                if span > window:
                    continue
                gap = min(abs(t[i] - t[j]) for i in groups[a] for j in groups[b])
                if best is None or (gap, a, b) < best:
                    best = (gap, a, b)
        if best is None:
            return groups
        _, a, b = best
        groups[a] += groups[b]
        rooms[a] |= rooms[b]
        del groups[b], rooms[b]


# ---------------------------------------------------------------- основной алгоритм


def group(V: np.ndarray, buildings: list[str], rooms: list[str], times, depts: list[str] | None = None,
          eligible: list[bool] | None = None, params: Params | None = None,
          live: list[bool] | None = None) -> GroupResult:
    """V — нормированные эмбеддинги (n×d); buildings — каноническое здание или ''; rooms — номер или '';
    times — pandas Timestamp/NaT; depts — отдел маршрутизатора; eligible — кого группировать (жалобы)."""
    p = params or Params()
    n = len(V)
    eligible = eligible if eligible is not None else [True] * n
    t = np.array([(x.value / DAY_NS) if x is not None and x == x else np.nan for x in times], dtype=float)
    t = np.where(np.isnan(t), np.nanmedian(t) if np.isfinite(t).any() else 0.0, t)
    S = V @ V.T
    if p.time_penalty:
        gap = np.abs(t[:, None] - t[None, :])
        S = S - p.time_penalty * np.minimum(gap / p.time_scale, 1.0)
    if depts is not None and p.dept_penalty:
        d = np.array(depts)
        S = S - p.dept_penalty * (d[:, None] != d[None, :])

    live = live if live is not None else [False] * n
    located = [i for i in range(n) if eligible[i] and buildings[i] and not live[i]]
    unlocated = [i for i in range(n) if eligible[i] and not buildings[i] and not live[i]]

    # Проход 1
    cl_loc, blocked = agglomerate(S, located, buildings, p.threshold)
    cl_unl, _ = agglomerate(S, unlocated, [""] * n, p.threshold)

    # Проход 2
    loc_clusters = [(c, buildings[c[0]]) for c in cl_loc]
    own = {i: c for c in cl_unl for i in c}
    attach: dict[int, int] = {}       # i → номер кластера со зданием
    candidates_idx: dict[int, list[int]] = {}

    def score(i, members):
        sims = np.sort(S[i, [m for m in members if m != i]])[::-1]
        return float(sims[:p.top_k].mean()) if len(sims) else -1.0

    for i in unlocated:
        opts = []  # (счёт, тип, номер)
        for ci, (c, b) in enumerate(loc_clusters):
            if np.min(np.abs(t[c] - t[i])) > p.time_window:
                continue
            s = score(i, c)
            if rooms[i] and any(rooms[m] == rooms[i] for m in c):
                s += p.room_bonus
            if s >= p.attach_threshold:
                opts.append((s, "loc", ci))
        if len(own[i]) > 1:
            opts.append((score(i, own[i]), "own", -1))
        if not opts:
            continue
        opts.sort(key=lambda x: (-x[0], x[1], x[2]))
        best = opts[0]
        if best[1] != "loc":
            continue
        second = opts[1][0] if len(opts) > 1 else -1.0
        if best[0] - second >= p.margin:
            attach[i] = best[2]
        else:
            candidates_idx[i] = [o[2] for o in opts if o[1] == "loc" and best[0] - o[0] < p.margin]

    # Сборка проблем
    final = []  # (members, building)
    for ci, (c, b) in enumerate(loc_clusters):
        final.append((sorted(c + [i for i, a in attach.items() if a == ci]), b))
    for c in cl_unl:
        rest = [i for i in c if i not in attach]
        if rest:
            final.append((rest, ""))
    final.sort(key=lambda x: (-len(x[0]), x[0][0]))

    # Живые обращения: приписать к готовым проблемам базы (порядок проблем и метки не меняются)
    live_cands: dict[int, list[int]] = {}
    if any(live):
        for i in [j for j in range(n) if live[j] and eligible[j]]:
            opts = []   # (счёт, номер в final); одиночные жалобы базы лежат в final кластерами из одного
            for fi, (m, b) in enumerate(final):
                if buildings[i] and b and b != buildings[i]:
                    continue                      # запрет: разные здания
                if not buildings[i] and b and np.min(np.abs(t[m] - t[i])) > p.time_window:
                    continue                      # как проход 2: без места — только к свежему кластеру со зданием
                s_ = score(i, m)
                if rooms[i] and any(rooms[x] == rooms[i] for x in m):
                    s_ += p.room_bonus
                if s_ >= p.threshold:
                    opts.append((s_, fi))
            if not opts:
                continue
            opts.sort(key=lambda x: (-x[0], x[1]))
            best, second = opts[0], (opts[1][0] if len(opts) > 1 else -1.0)
            if not buildings[i] and best[0] - second < p.margin:
                live_cands[i] = [o[1] for o in opts if best[0] - o[0] < p.margin]
                continue
            m, b = final[best[1]]
            final[best[1]] = (sorted(m + [i]), b or buildings[i])
            if not buildings[i] and b:
                attach[i] = -1                    # «место не указано» — приклеено к проблеме со зданием

    problem = [""] * n
    incident = [""] * n
    building_of, members_of = {}, {}
    label_of_loc = {}
    k = 0
    for members, b in final:
        if len(members) < 2:
            continue
        k += 1
        lab = f"G{k:03d}"
        building_of[lab], members_of[lab] = b, members
        for i in members:
            problem[i] = lab
        for ci, (c, bb) in enumerate(loc_clusters):
            if set(c) <= set(members):
                label_of_loc[ci] = lab
        room_keys = [f"{b}/{rooms[i]}" if rooms[i] else "" for i in range(n)]
        incs = split_incidents(members, t, room_keys, p.incident_window)
        for j, g in enumerate(incs, 1):
            for i in g:
                incident[i] = f"{lab}-I{j:02d}" if len(g) > 1 else ""

    def lab_of(ci):
        return label_of_loc.get(ci) or next((problem[m] for m in loc_clusters[ci][0] if problem[m]), "") \
            or f"single:{loc_clusters[ci][0][0]}"

    candidates = {i: sorted({lab_of(ci) for ci in cis}) for i, cis in candidates_idx.items() if not problem[i]}
    for i, fis in live_cands.items():
        labs = sorted({problem[final[fi][0][0]] for fi in fis if problem[final[fi][0][0]]})
        if labs and not problem[i]:
            candidates[i] = labs
    blocked_lab = []
    for a, b, s, why in blocked:
        la, lb = problem[a[0]] or f"single:{a[0]}", problem[b[0]] or f"single:{b[0]}"
        blocked_lab.append((la, lb, s, why))
    return GroupResult(problem, incident, set(attach), candidates, blocked_lab, building_of, members_of)


# ---------------------------------------------------------------- оценка на dev


def _main():
    import argparse
    import csv
    import itertools
    import sys
    from pathlib import Path

    from unipulse.embed import Embedder, embed_text
    from unipulse.intent import rule_intent
    from unipulse.io import load_appeals
    from unipulse.location import extract
    from unipulse.pii import mask
    from unipulse.router import Router

    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / "scripts"))
    import evaluate as ev

    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--grid", action="store_true")
    ap.add_argument("--no-constraint", action="store_true", help="абляция: без запрета по зданию")
    ap.add_argument("--all-intents", action="store_true", help="абляция: группировать и вопросы/просьбы")
    ap.add_argument("--llm", action="store_true", help="суть и намерение от LLM (только кэш: сначала прогон стадии llm)")
    ap.add_argument("--text", default="ess_text", choices=["essence", "ess_sym", "ess_text", "obj_sym", "text"],
                    help="что эмбеддить при --llm: суть / суть+симптом / суть+текст без места / объект+симптом / текст")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    df = load_appeals(root / f"data/appeals_{a.split}.csv")
    masked = [mask(x)[0] for x in df.text]
    locs = [extract(m, b, r) for m, b, r in zip(masked, df.building, df.room)]
    prepared = [embed_text(m, l) for m, l in zip(masked, locs)]
    exs = None
    if a.llm:
        from unipulse.extract import Extractor, essence_text
        from unipulse.llm import LLM
        exs = Extractor(LLM(offline=True)).extract_many(masked)
        print(f"из кэша LLM: {sum(e.source != 'rules' for e in exs)}/{len(exs)}")
        def pick(e, t):
            if e.source == "rules":
                return t
            return {"essence": e.essence, "ess_sym": f"{e.essence}. {e.symptom}", "ess_text": f"{e.essence}. {t}",
                    "obj_sym": f"{e.object}: {e.symptom}", "text": t}[a.text]
        prepared = [pick(e, t) for e, t in zip(exs, prepared)]
    emb = Embedder()
    V = emb.encode(prepared)
    routes = Router(emb).route_batch(masked, prepared, [l.kind for l in locs])
    depts = [r.department_id for r in routes]
    if exs:
        from unipulse.pipeline import LLM_ROUTE_CONF
        depts = [e.department_id if e.department_id and e.department_id != r.department_id and
                 (r.department_id == "UNKNOWN" or r.confidence < LLM_ROUTE_CONF) else r.department_id
                 for e, r in zip(exs, routes)]
    buildings = [l.building for l in locs]
    if a.no_constraint:
        buildings = [""] * len(locs)
    rooms = [l.room for l in locs]
    intents = [e.intent for e in exs] if exs else [rule_intent(x) for x in masked]
    eligible = [True] * len(intents) if a.all_intents else [x == "complaint" for x in intents]
    gold = ev.load_gold(root / f"data/appeals_{a.split}_gold.csv")
    ids = list(df.id)

    def run(prm):
        res = group(V, buildings, rooms, list(df.ts), depts, eligible=eligible, params=prm)
        pred = {i: res.problem[k] for k, i in enumerate(ids)}
        gl = {i: gold[i]["problem_id"] for i in ids}
        topic = {i: gold[i]["topic_id"] for i in ids}
        pw = ev.pairwise(gl, pred, lambda x, y: bool(topic[x]) and topic[x] == topic[y])
        det = ev.problem_detection(gold, pred)
        imp = ev.impure_clusters(gold, pred)
        return res, pw, sum(d["found"] for d in det), len(imp)

    if a.grid:
        rows = []
        ths = (0.62, 0.64, 0.65, 0.66, 0.67, 0.68, 0.70) if a.llm else (0.58, 0.62, 0.66, 0.70)
        for th, at, tp, dp in itertools.product(ths, (0.60,), (0.15,), (0.10,)):
            _, pw, found, imp = run(Params(threshold=th, attach_threshold=at, time_penalty=tp, dept_penalty=dp))
            rows.append((pw["precision"], pw["recall"], found, imp, th, at, tp, dp))
        print("P      R      найдено смеш.  threshold attach time  dept")
        for r in sorted(rows, key=lambda r: (r[4], r[5], r[6], r[7])):
            print(f"{r[0]:.1%} {r[1]:.1%}  {r[2]:2d}/12   {r[3]:2d}     {r[4]:.2f}     {r[5]:.2f}   {r[6]:.2f}  {r[7]:.2f}")
        return

    res, pw, found, imp = run(params_for(bool(exs) and a.text == "ess_text"))
    print(f"pairwise P {pw['precision']:.1%} R {pw['recall']:.1%}; найдено {found}/12; смешанных {imp}; "
          f"приклеено без места {len(res.no_place)}, «возможно связано» {len(res.candidates)}, "
          f"заблокировано слияний {len(res.blocked)}")
    out = Path(a.out or root / f"out/pred_group_{a.split}.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "department_id", "problem_id", "incident_id"])
        for k, i in enumerate(ids):
            w.writerow([i, depts[k], res.problem[k], res.incident[k]])
    print(f"→ {out}")
    for i, c in res.candidates.items():
        print(f"  возможно связано: {ids[i]} {c}  | {masked[i][:70]}")
    for la, lb, s, why in res.blocked[:10]:
        print(f"  НЕ объединили {la} и {lb} ({s:.2f}): {why}")


if __name__ == "__main__":
    _main()
