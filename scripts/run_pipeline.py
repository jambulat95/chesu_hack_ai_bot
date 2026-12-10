#!/usr/bin/env python3
"""UniPulse: прогон пайплайна по файлу обращений.

  .venv/bin/python scripts/run_pipeline.py --input data/appeals_dev.csv --no-llm
  .venv/bin/python scripts/run_pipeline.py --input data/appeals_dev.csv --stage embed --eval
  .venv/bin/python scripts/run_pipeline.py --input обращения.xlsx --out out/pred_new.csv

Выход:
  out/pred_<имя>_<стадия>.csv     — предсказания в формате scripts/evaluate.py
  out/result_<имя>_<стадия>.json  — полный результат для UI (только маскированный текст)
  --xlsx                          — дополнительно Excel-выгрузка обращений с маршрутом и группами

Стадии (накопительные, для абляции): baseline → embed → location → llm → verify.
--no-llm ограничивает стадию уровнем location (полный режим без LLM).
--eval прогоняет evaluate.py, если рядом с входом есть *_gold.csv (только для своих dev/test).
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from unipulse.io import export, load_appeals  # noqa: E402
from unipulse.pipeline import STAGES, predictions, run  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="CSV/XLSX с обращениями")
    ap.add_argument("--out", help="путь к CSV предсказаний (по умолчанию out/pred_<имя>_<стадия>.csv)")
    ap.add_argument("--stage", choices=STAGES, default="verify", help="до какой стадии работать (по умолчанию все)")
    ap.add_argument("--no-llm", action="store_true", help="без LLM (стадия не выше location)")
    ap.add_argument("--eval", action="store_true", help="оценить по *_gold.csv рядом с входом")
    ap.add_argument("--xlsx", action="store_true", help="дополнительно выгрузить XLSX")
    a = ap.parse_args()

    src = Path(a.input)
    name = src.stem.replace("appeals_", "")
    t0 = time.time()
    df = load_appeals(src)
    print(f"загружено {len(df)} обращений из {src}")
    result = run(df, stage=a.stage, no_llm=a.no_llm)
    stage = result["meta"]["stage"]

    pred_path = Path(a.out) if a.out else ROOT / "out" / f"pred_{name}_{stage}.csv"
    json_path = pred_path.with_name(pred_path.name.replace("pred_", "result_", 1)).with_suffix(".json")
    export(predictions(result), pred_path)
    export(result, json_path)
    if a.xlsx:
        rows = [{"id": x["id"], "дата": x["date"], "текст (маскирован)": x["text"], "намерение": x["intent"],
                 "место": x["location"]["label"], "отдел": x["route"]["department_id"],
                 "уверенность": x["route"]["confidence"], "проблема": x["problem_id"],
                 "инцидент": x["incident_id"], "место не указано": x["place_not_specified"],
                 "возможно связано": "; ".join(x["possibly_related"])} for x in result["appeals"]]
        export(rows, pred_path.with_suffix(".xlsx"))

    m = result["meta"]
    print(f"стадия {stage} (запрошено {m['stage_requested']}): проблем {m['n_problems']}, "
          f"в них обращений {m['n_in_problems']}, «возможно связано» {m['n_possibly_related']}; "
          f"намерения {m['intents']}; ПДн замаскировано {m['pii_masked']}")
    print(f"время: {m['timings_sec']}, всего {time.time() - t0:.1f} с")
    print(f"→ {pred_path}\n→ {json_path}")

    if a.eval:
        gold = src.with_name(src.stem + "_gold.csv")
        if gold.exists():
            subprocess.run([sys.executable, str(ROOT / "scripts" / "evaluate.py"), "--pred", str(pred_path),
                            "--gold", str(gold)], check=False)
        else:
            print(f"! нет {gold.name} — оценка пропущена")


if __name__ == "__main__":
    main()
