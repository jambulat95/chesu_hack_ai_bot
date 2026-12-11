# API локального сервера UniPulse (T16)

Запуск: `.venv/bin/python -m unipulse.server [--input data/appeals_dev.csv] [--port 8765] [--llm]` → `http://127.0.0.1:8765/`.
Слушает только 127.0.0.1, внешних запросов нет. Отдаёт статику из `web/` и JSON API. Старт ~10 с (прогрев bge-m3), полный пересчёт датасета 0.3–0.8 с.
В `.claude/launch.json` есть конфигурация `unipulse-server` (порт 8766), рядом прежняя статика `unipulse-web` (8765, только `demo.js`).

Без сервера интерфейс может читать `web/data/demo.js` (`window.UNIPULSE_DATA`, тот же формат, что `/api/data`):
`.venv/bin/python scripts/run_pipeline.py --input data/appeals_dev.csv --no-llm && .venv/bin/python scripts/build_ui_data.py`.

| Метод | Путь | Вход | Выход |
|---|---|---|---|
| GET | `/api/health` | — | `{ok, dataset, n_appeals, added, live_ids, stage, llm, recompute_sec, version}`; `live_ids` — id живых обращений из `/api/appeal`, по ним чат студента узнаёт о сбросе |
| GET | `/api/data` | — | `{meta, departments, groups, problems, appeals, common_causes, data_version}` — формат в `unipulse/ui_data.py` |
| POST | `/api/appeal` | `{text, building?, room?, date?}` | `{appeal, group, problem, steps, data_version, recompute_sec}`; `steps[] {step, text, detail}` — «что сделала система» для формы студента (маскирование → понимание → маршрут → связь → повтор → почему НЕ объединили → черновик → время); текст маскируется до всего остального; дата по умолчанию = последняя в датасете + 1 ч |
| POST | `/api/reset` | — | убирает обращения, добавленные через `/api/appeal`; номера `NEW-…` после сброса и перезапуска **не повторяются** (счётчик `out/actions/<датасет>.seq` + номера из журнала), иначе старые ответы из журнала приклеились бы к новым обращениям |
| POST | `/api/upload?name=файл.csv` | тело — байты CSV/XLSX | новый текущий датасет `{ok, dataset, n_appeals}` |
| GET | `/api/actions` | — | `{actions: [...]}` |
| POST | `/api/actions` | `{type, target, appeal_ids?, ...}` — `type`: approve / reassign / exclude / split / confirm / … | дописывает в `out/actions/<датасет>.jsonl` с полем `at` |
| GET | `/api/export?format=csv\|xlsx\|json` | — | файл: обращения с отделом, группой, черновиком и последним действием оператора |

Ошибки: `{"error": "..."}` с кодом 400/404/500; тексты обращений в лог сервера не пишутся.
После `/api/appeal`, `/api/reset`, `/api/upload` идентификаторы проблем (`G001`…) пересчитываются — интерфейсу перечитать `/api/data` по `data_version`.

## Главное в `/api/data`

- `groups[]` — очередь оператора: `kind` incident | problem_rest | single; `draft` (общий текст для группы), `draft_mode` known | single | answer | no_answer | unknown, `operator_note`, `checklist`, `regulation {id,title,sla,text}`, `precedent {id,title,location,resolution,days,closed,score,alternatives}`, `kb[]` (пункты положений для вопросов, `cited`), `repeat_of {gid,start,gap_days,reason}`, `why_merged[]`, `why_not[] {ref,text,place,similarity,kind,reason}`, `route_confidence`, `route_alternatives`, `needs_review`.
- `problems[]` — карточки руководства по приоритету: `title`, `size`, `n_incidents`, `places`, `rooms`, `period`, `quotes[] {id,text,place}`, `priority` (число) + `priority_level` + `priority_detail` (компоненты и формула), `repeat_after_fix`, `history_here`, `why_merged`, `why_not`, `recommendation`, `incidents[]`, `groups[]`, `needs_review`, `checks`, `common_cause` (ссылка на гипотезу или null).
- `common_causes[]` — гипотезы «возможна общая причина» (T06b): похожие проблемы в разных зданиях с одновременными всплесками; карточки не объединяются. Поля — в docs/fields.md.
- `appeals[]` — каждое обращение с `draft {mode,text,operator_note,checklist,checks,source}`, `answer` (для вопросов), `route`, `location`, `gid`.
