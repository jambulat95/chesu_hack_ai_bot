"""Загрузка обращений из CSV/XLSX с сопоставлением колонок и экспорт результатов.

Внутренний формат — DataFrame со строковыми колонками:
  id, date (ISO «YYYY-MM-DD HH:MM» или ''), text, building, room
и служебной колонкой ts (pandas.Timestamp или NaT) для окон времени.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pandas as pd

CANON = ["id", "date", "text", "building", "room"]

# Синонимы названий колонок (сравнение после нормализации: нижний регистр, без пробелов/знаков).
ALIASES = {
    "id": ["id", "ид", "номер", "номеробращения", "appealid", "ticketid", "№", "n"],
    "date": ["date", "дата", "датаобращения", "datetime", "created", "createdat", "время", "датаивремя", "timestamp"],
    "text": ["text", "текст", "текстобращения", "обращение", "сообщение", "message", "описание",
             "description", "body", "содержание", "жалоба"],
    "building": ["building", "корпус", "здание", "объект", "место", "location", "корп"],
    "room": ["room", "аудитория", "ауд", "кабинет", "каб", "помещение", "комната", "classroom"],
}


def _norm_col(name) -> str:
    return re.sub(r"[\s_\-.,:;()«»\"']+", "", str(name).strip().lower()).replace("ё", "е")


def map_columns(columns) -> dict:
    """Возвращает {исходное_имя: каноническое}. Текст обязателен; если не найден по имени — ValueError."""
    mapping, used = {}, set()
    normed = {c: _norm_col(c) for c in columns}
    # 1) точные совпадения с синонимами
    for canon, names in ALIASES.items():
        for c, n in normed.items():
            if c not in mapping and canon not in used and n in names:
                mapping[c] = canon
                used.add(canon)
    # 2) вхождение синонима в имя колонки («Текст обращения студента», «Корпус/здание»)
    for canon, names in ALIASES.items():
        if canon in used:
            continue
        for c, n in normed.items():
            if c not in mapping and any(len(a) >= 4 and a in n for a in names):
                mapping[c] = canon
                used.add(canon)
                break
    if "text" not in used:
        raise ValueError(f"Не нашёл колонку с текстом обращения среди {list(columns)}")
    return mapping


def _clean(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    if s.lower() in ("nan", "none", "null", "-", "—"):
        return ""
    if re.fullmatch(r"\d+\.0", s):  # 305.0 из Excel
        s = s[:-2]
    return s


def _read_raw(path: Path) -> pd.DataFrame:
    suf = path.suffix.lower()
    if suf in (".xlsx", ".xlsm", ".xls"):
        return pd.read_excel(path, dtype=str)
    # CSV: определяем разделитель (запятая / точка с запятой / таб) и кодировку
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError(f"Не удалось определить кодировку {path}")
    try:
        sep = csv.Sniffer().sniff(text[:4096], delimiters=",;\t").delimiter
    except csv.Error:
        sep = ","
    from io import StringIO  # stdlib io (модуль пакета называется так же, импорт абсолютный)
    return pd.read_csv(StringIO(text), sep=sep, dtype=str, keep_default_na=False)


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    mapping = map_columns(df.columns)
    out = df.rename(columns=mapping)[list(mapping.values())].copy()
    for c in CANON:
        if c not in out.columns:
            out[c] = ""
        out[c] = out[c].map(_clean)
    out = out[out["text"] != ""].reset_index(drop=True)
    # id: генерируем, если нет или есть дубли/пустые
    if (out["id"] == "").any() or out["id"].duplicated().any():
        out["id"] = [i if i and not d else f"A-{k + 1:04d}"
                     for k, (i, d) in enumerate(zip(out["id"], out["id"].duplicated()))]
    iso = out["date"].str.match(r"^\d{4}-") | (out["date"] == "")
    ts = pd.to_datetime(out["date"], errors="coerce", format="mixed", dayfirst=not iso.all())
    out["ts"] = ts
    out["date"] = [t.strftime("%Y-%m-%d %H:%M") if pd.notna(t) else "" for t in ts]
    return out[CANON + ["ts"]]


def load_appeals(path) -> pd.DataFrame:
    """CSV/XLSX → нормализованный DataFrame (id, date, text, building, room, ts)."""
    return normalize(_read_raw(Path(path)))


def load_table(path) -> list[dict]:
    """Справочники (departments, precedents, regulations) как список словарей."""
    return list(csv.DictReader(open(path, encoding="utf-8-sig")))


# ---------------------------------------------------------------- экспорт


def _jsonable(o):
    if isinstance(o, pd.Timestamp):
        return o.strftime("%Y-%m-%d %H:%M") if pd.notna(o) else None
    if isinstance(o, set):
        return sorted(o)
    if hasattr(o, "item"):  # numpy-скаляры
        return o.item()
    if hasattr(o, "tolist"):
        return o.tolist()
    raise TypeError(f"не сериализуется: {type(o)}")


def export(data, path) -> Path:
    """DataFrame / список словарей → CSV, XLSX или JSON по расширению. JSON принимает любой dict."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    suf = path.suffix.lower()
    if suf == ".json":
        if isinstance(data, pd.DataFrame):
            data = data.drop(columns=["ts"], errors="ignore").to_dict(orient="records")
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=_jsonable), encoding="utf-8")
        return path
    df = data if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    df = df.drop(columns=["ts"], errors="ignore")
    if suf in (".xlsx", ".xlsm"):
        df.to_excel(path, index=False)
    elif suf == ".csv":
        df.to_csv(path, index=False, encoding="utf-8")
    else:
        raise ValueError(f"Неизвестный формат экспорта: {suf}")
    return path
