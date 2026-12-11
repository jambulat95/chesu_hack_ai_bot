"""Прогрев кэша LLM для живого демо (12.12).

Вероятные фразы жюри проходят тот же путь, что живое обращение через /api/appeal: обращение добавляется
к демо-набору и пайплайн пересчитывается с живой моделью — извлечение, ответ по базе знаний, черновик.
Всё, что модель уже знала, берётся из кэша; модель зовётся только для новой фразы. На сцене эти фразы
потом разбираются из кэша за доли секунды. Сервер можно не останавливать: кэш — общие файлы out/cache/llm.

Запуск (модель: UNIPULSE_LLM_URL/KEY для 14B на домашнем ПК, иначе qwen3:4b в Ollama на MacBook):
    .venv/bin/python scripts/warm_demo.py            # все фразы
    .venv/bin/python scripts/warm_demo.py "своя фраза" "ещё одна"
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PHRASES = [
    # кнопки пульта и подсказки в чате студента
    "Опять нет интернета в 305 аудитории третьего корпуса, ничего не грузится",
    "В 305 аудитории третьего корпуса не работает проектор",
    "Как оформить академ?",
    "Здравствуйте, я Иван Петров, группа ИВТ-21, телефон 8 928 123-45-67. В общежитии №2 третий день нет горячей воды",
    # что может продиктовать жюри
    "Нет интернета в 305",
    "В 305 снова не работает проектор",
    "В общежитии №2 нет горячей воды",
    "Не пришла стипендия за ноябрь",
    "Как получить справку об обучении?",
    "Где взять справку для военкомата?",
    "Не работает Wi-Fi в библиотеке",
    "В расписании UComplex не та аудитория у пары по физике",
    "Сломался принтер в аудитории 214 корпуса 4",
    "Как восстановиться после отчисления?",
    "В туалете на третьем этаже первого корпуса течёт кран",
    "Охранник не пускает без пропуска, а пропуск ещё не выдали",
    "Можно ли перевестись на бюджет?",
    "Когда пересдача по матанализу?",
    "В читальном зале холодно, батареи не греют",
    "В столовой второго корпуса опять холодная еда",
]


def main():
    from unipulse.server import State, new_appeal_row
    phrases = sys.argv[1:] or PHRASES
    t_all = time.time()
    st = State(ROOT / "data" / "appeals_demo.csv", use_llm=True)
    print("модели:", ", ".join(f"{s['backend']}={s['model']} {'вкл' if s['up'] else 'нет'}" for s in st.llm.status()))
    for i, text in enumerate(phrases, 1):
        row = new_appeal_row({"text": text}, st.base, 0, "")
        row["id"] = "WARM-001"
        st.added = [row]
        t0 = time.time()
        st.recompute(offline_llm=False)
        a = next(x for x in st.ui["appeals"] if x["id"] == "WARM-001")
        d = a.get("draft") or {}
        print(f"{i:2}/{len(phrases)} {time.time() - t0:5.1f} с  {a['route']['department_id']:8} {a['intent']:9} "
              f"черновик: {d.get('source', '—'):16} {text[:60]}", flush=True)
    st.added = []
    print(f"готово за {time.time() - t_all:.0f} с")


if __name__ == "__main__":
    main()
