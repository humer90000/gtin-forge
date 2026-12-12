# optional local OCR (Tesseract). Used lazily: only when cheaper evidence is not enough
from __future__ import annotations

import os
import shutil
from typing import Optional

from PIL import Image

# Tesseract spawns its own OpenMP threads; with many worker threads that oversubscribes the CPU badly.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

_AVAILABLE: Optional[bool] = None


def available() -> bool:
    global _AVAILABLE
    if _AVAILABLE is None:
        try:
            import pytesseract  # noqa: F401
            _AVAILABLE = shutil.which("tesseract") is not None
        except ImportError:
            _AVAILABLE = False
    return _AVAILABLE


def read_text(im: Image.Image, max_side: int = 720, lang: str = "eng", timeout: int = 20) -> str:
    if not available():
        return ""
    import pytesseract  # noqa: F401
    im = im.convert("L")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    texts = []
    try:
        # pass 1: sparse text on the raw image; pass 2: hard-thresholded (light boxes with dark print, e.g. weight badges)
        texts.append(pytesseract.image_to_string(im, lang=lang, config="--psm 11", timeout=timeout))
        texts.append(pytesseract.image_to_string(im.point(lambda v: 255 if v > 200 else 0), lang=lang,
                                                 config="--psm 6", timeout=timeout))
    except Exception:
        pass
    return "\n".join(texts).lower()
