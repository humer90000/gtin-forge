# language packs: tiny YAML files with multipack words, stopwords and extra unit aliases
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List

import yaml

_DIR = Path(__file__).parent / "lang"


@dataclass
class Lang:
    multipack_words: List[str] = field(default_factory=list)
    stopwords: set = field(default_factory=set)
    extra_units: Dict[str, str] = field(default_factory=dict)
    _mp_re: re.Pattern | None = None

    def multipack_rx(self) -> re.Pattern:
        if self._mp_re is None:
            words = sorted({w.lower() for w in self.multipack_words}, key=len, reverse=True)
            alt = "|".join(re.escape(w) for w in words) or r"(?!x)x"
            generic = r"\b\d{1,3}\s*[- ]?(?:pack|pk|er-pack)\b|\bx\s?\d{1,3}\s*(?:pack|pk)\b"
            self._mp_re = re.compile(rf"(?<!\w)(?:{alt})(?!\w)|{generic}", re.IGNORECASE)
        return self._mp_re


_CACHE: Dict[tuple, Lang] = {}


def load(packs: Iterable[str] = ("default",)) -> Lang:
    key = tuple(packs)
    if key in _CACHE:
        return _CACHE[key]
    lang = Lang()
    for name in key:
        path = Path(name) if name.endswith(".yaml") else _DIR / f"{name}.yaml"
        if not path.exists():
            raise FileNotFoundError(f"language pack not found: {name}")
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        lang.multipack_words += list(data.get("multipack_words", []))
        lang.stopwords |= {str(w).lower() for w in data.get("stopwords", [])}
        lang.extra_units.update(data.get("extra_units", {}) or {})
    _CACHE[key] = lang
    return lang
