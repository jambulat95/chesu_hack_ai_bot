"""Готовит данные для веб-интерфейса из результата пайплайна.

    .venv/bin/python scripts/build_ui_data.py [--result out/result_dev_location.json] [--out web/data/demo.js]

Пишет `window.UNIPULSE_DATA = {...}` (работает и с file://, без сервера). Тот же JSON отдаёт
локальный сервер на `GET /api/data` (unipulse/server.py). Формат — unipulse/ui_data.py.
С T16 адаптер не подбирает ничего сам: карточки, черновики, прецеденты и пункты базы знаний —
из пайплайна (cards.py, drafts.py, precedents.py, answer.py). Только маскированный текст.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unipulse.ui_data import to_ui  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--result", default=str(ROOT / "out" / "result_dev_location.json"))
    ap.add_argument("--out", default=str(ROOT / "web" / "data" / "demo.js"))
    a = ap.parse_args()
    src = Path(a.result)
    res = json.loads(src.read_text(encoding="utf-8"))
    if "cards" not in res:
        raise SystemExit(f"{src}: нет карточек — пересоберите результат: scripts/run_pipeline.py --input ... ")
    data = to_ui(res, source=src.name)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("window.UNIPULSE_DATA = " + json.dumps(data, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"{out}: групп {len(data['groups'])}, проблем {len(data['problems'])}, обращений {len(data['appeals'])}, "
          f"{out.stat().st_size // 1024} КБ")


if __name__ == "__main__":
    main()
