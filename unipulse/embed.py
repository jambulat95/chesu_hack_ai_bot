"""Эмбеддинги bge-m3 (локально, MPS) с кэшем на диск.

Почему не сырой текст: bge-m3 цепляется за номер аудитории («проектор в 305» ближе к «нет интернета в 305»,
чем к перефразировке той же проблемы). Поэтому перед эмбеддингом:
  место вырезается (location.strip_location: номер уходит, тип «в столовой / в общежитии» остаётся),
  ПДн-плейсхолдеры и вежливый шум («Здравствуйте!», «Спасибо.», «Срочно!!!») убираются.
Место проверяется отдельно — запретом в group.py.

  emb = Embedder();  V = emb.encode(texts)   # (n, 1024), нормированные: косинус = скалярное произведение
  embed_text(masked_text, loc)               # подготовка текста

Самопроверка: .venv/bin/python -m unipulse.embed
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

import numpy as np

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "out" / "cache"
MODEL_NAME = "BAAI/bge-m3"

PII_TOKENS = re.compile(r"<(?:ФИО|ТЕЛЕФОН|EMAIL|ЗАЧЁТКА|ГРУППА|ДОКУМЕНТ)>")
NOISE = re.compile(
    r"(?i)(?:^|(?<=[\s.!?,]))(?:здравствуйте|добрый\s+(?:день|вечер)|доброе\s+утро|привет|спасибо(?:\s+заранее)?"
    r"|пожалуйста|пж|срочно|прошу\s+разобраться|сколько\s+можно|студент(?:ка)?\s+группы"
    r"|пишите\s+на|тел\.?|зач[её]тная\s+книжка\s*№?|с\s+уважением)(?=[\s.!?,]|$)[!.?,]*")


def embed_text(masked_text: str, loc=None) -> str:
    """Маскированный текст → текст для эмбеддинга (без места, ПДн и вежливостей)."""
    from unipulse.location import strip_location

    t = strip_location(masked_text, loc) if loc is not None else masked_text
    t = PII_TOKENS.sub(" ", t)
    t = NOISE.sub(" ", t)
    t = re.sub(r"\s+([,.!?)])", r"\1", t)
    t = re.sub(r"(?:^|\s)[,.!?]+(?=\s|$)", " ", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" ,.;—-")
    return t or masked_text.strip()


def _device() -> str:
    import torch
    if torch.backends.mps.is_available():
        return "mps"
    return "cuda" if torch.cuda.is_available() else "cpu"


class Embedder:
    def __init__(self, model_name: str = MODEL_NAME, cache_dir: Path = CACHE_DIR, batch_size: int = 32):
        self.model_name = model_name
        self.batch_size = batch_size
        self._model = None
        safe = re.sub(r"[^\w.-]", "_", model_name)
        self.cache_path = Path(cache_dir) / f"emb_{safe}.npz"
        self._cache: dict[str, np.ndarray] = {}
        self._dirty = False
        if self.cache_path.exists():
            z = np.load(self.cache_path)
            self._cache = dict(zip(z["keys"].tolist(), z["vecs"]))

    @property
    def model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self.model_name, device=_device())
        return self._model

    def _key(self, text: str) -> str:
        return hashlib.sha1(f"{self.model_name}\n{text}".encode("utf-8")).hexdigest()

    def encode(self, texts: list[str], save: bool = True) -> np.ndarray:
        keys = [self._key(t) for t in texts]
        todo = list(dict.fromkeys(t for t, k in zip(texts, keys) if k not in self._cache))
        if todo:
            vecs = self.model.encode(todo, batch_size=self.batch_size, normalize_embeddings=True,
                                     convert_to_numpy=True, show_progress_bar=len(todo) > 200)
            for t, v in zip(todo, vecs):
                self._cache[self._key(t)] = v.astype(np.float32)
            self._dirty = True
            if save:
                self.save()
        if not texts:
            return np.zeros((0, 1024), dtype=np.float32)
        return np.stack([self._cache[k] for k in keys])

    def save(self):
        if not self._dirty:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        keys = np.array(list(self._cache.keys()))
        vecs = np.stack(list(self._cache.values()))
        tmp = self.cache_path.with_name(self.cache_path.stem + ".tmp.npz")
        np.savez(tmp, keys=keys, vecs=vecs)
        tmp.replace(self.cache_path)
        self._dirty = False


def cosine(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Векторы уже нормированы: косинус = скалярное произведение."""
    return a @ b.T


# ---------------------------------------------------------------- самопроверка


def _selfcheck():
    import time

    from unipulse.io import load_appeals
    from unipulse.location import extract
    from unipulse.pii import mask

    pairs = [
        # (запрос, правильная пара, ловушка с тем же номером) — ожидаем: правильная ближе ловушки
        ("Не работает проектор в ауд. 305.", "Проектор в 312 ауд. показывает изображение зелёным цветом.",
         "Нет интернета в ауд. 305."),
        ("Пропала сеть в корп. 3, ничего не грузится.", "Wi-Fi в 318 то появляется, то пропадает.",
         "Холодно в корпусе 3, батареи еле тёплые."),
        ("Нет Wi-Fi в ауд. 305 (корпус 3), на паре не смогли зайти в UComplex.",
         "Интернет лёг в 312-й аудитории, уже вторую пару сидим без сети.",
         "Мультимедиа в 305 ауд. не включается."),
    ]
    emb = Embedder()
    print("запрос → правильная / ловушка   (сырой текст | подготовленный)")
    for q, good, trap in pairs:
        raw = emb.encode([q, good, trap])
        prep_txt = [embed_text(mask(x)[0], extract(mask(x)[0])) for x in (q, good, trap)]
        prep = emb.encode(prep_txt)
        r, p = cosine(raw[:1], raw[1:])[0], cosine(prep[:1], prep[1:])[0]
        flag = lambda s: "✓" if s[0] > s[1] else "✗"
        print(f"  {flag(r)} {r[0]:.2f}/{r[1]:.2f} | {flag(p)} {p[0]:.2f}/{p[1]:.2f}   {prep_txt}")

    df = load_appeals(ROOT / "data" / "appeals_dev.csv")
    texts = []
    for row in df.itertuples():
        m = mask(row.text)[0]
        texts.append(embed_text(m, extract(m, row.building, row.room)))
    for label in ("первый прогон", "из кэша"):
        e = Embedder()
        t0 = time.time()
        V = e.encode(texts)
        print(f"dev {len(texts)} текстов, {label}: {time.time() - t0:.1f} с, форма {V.shape}, "
              f"нормы {np.linalg.norm(V, axis=1).min():.3f}–{np.linalg.norm(V, axis=1).max():.3f}")
    print("примеры подготовки:")
    for row, t in list(zip(df.itertuples(), texts))[:200:25]:
        print(f"  {row.text[:70]!r}\n    → {t!r}")


if __name__ == "__main__":
    _selfcheck()
