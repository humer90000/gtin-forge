# pack-size parsing and comparison: the heart of "500 g vs 1 kg vs 3 x 500 g" detection
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from . import langpack

# alias -> (dimension, factor to base unit: g / ml / piece)
_UNITS = {
    "mg": ("mass", 0.001), "g": ("mass", 1.0), "gr": ("mass", 1.0), "gm": ("mass", 1.0),
    "gram": ("mass", 1.0), "grams": ("mass", 1.0), "gramm": ("mass", 1.0), "kg": ("mass", 1000.0),
    "kilo": ("mass", 1000.0), "kilos": ("mass", 1000.0), "oz": ("mass", 28.3495),
    "lb": ("mass", 453.592), "lbs": ("mass", 453.592),
    "г": ("mass", 1.0), "гр": ("mass", 1.0), "кг": ("mass", 1000.0), "мг": ("mass", 0.001),
    "ml": ("volume", 1.0), "cl": ("volume", 10.0), "dl": ("volume", 100.0), "l": ("volume", 1000.0),
    "lt": ("volume", 1000.0), "ltr": ("volume", 1000.0), "liter": ("volume", 1000.0),
    "litre": ("volume", 1000.0), "liters": ("volume", 1000.0), "litres": ("volume", 1000.0),
    "fl oz": ("volume", 29.5735), "floz": ("volume", 29.5735),
    "мл": ("volume", 1.0), "л": ("volume", 1000.0),
    "pcs": ("count", 1.0), "pc": ("count", 1.0), "pk": ("count", 1.0), "ct": ("count", 1.0),
    "count": ("count", 1.0), "pieces": ("count", 1.0), "piece": ("count", 1.0), "stk": ("count", 1.0),
    "шт": ("count", 1.0),
}
_NUM = r"\d+(?:[.,]\d+)?"


@dataclass(frozen=True)
class Quantity:
    dim: str            # mass | volume | count
    unit_size: float    # size of ONE unit in base units (g / ml / piece)
    mult: int = 1       # number of units in the pack
    raw: str = ""

    @property
    def total(self) -> float:
        return self.unit_size * self.mult

    def __str__(self) -> str:
        base = {"mass": "g", "volume": "ml", "count": "pcs"}[self.dim]
        s = f"{self.unit_size:g} {base}"
        return f"{self.mult} x {s}" if self.mult > 1 else s


def parse_number(s: str) -> float:
    # '0,5' -> 0.5 ; '1.000' -> 1000 ; '1,5' -> 1.5 ; '2.25' -> 2.25
    s = s.strip()
    m = re.fullmatch(r"(\d+)[.,](\d{3})", s)
    if m and not s.startswith("0"):
        return float(m.group(1) + m.group(2))
    return float(s.replace(",", "."))


def _unit_rx(lang: langpack.Lang) -> Tuple[re.Pattern, dict]:
    units = dict(_UNITS)
    for alias, dim in lang.extra_units.items():
        units[alias.lower()] = (dim, 1.0)
    alts = sorted(units, key=len, reverse=True)
    alt = "|".join(re.escape(a).replace(r"\ ", r"\s?") for a in alts)
    return alt, units


_RX_CACHE: dict = {}


def _compiled(lang: langpack.Lang):
    key = id(lang)
    if key not in _RX_CACHE:
        alt, units = _unit_rx(lang)
        end = r"(?![\w])"
        rx_mult_first = re.compile(rf"(?<![\w.,])(?P<m>\d{{1,3}})\s*[x×*]\s*(?P<n>{_NUM})\s*(?P<u>{alt}){end}", re.I)
        rx_mult_last = re.compile(rf"(?<![\w.,])(?P<n>{_NUM})\s*(?P<u>{alt})\s*[x×*]\s*(?P<m>\d{{1,3}})(?![\w.,])", re.I)
        rx_simple = re.compile(rf"(?<![\w.,/])(?P<n>{_NUM})\s*(?P<u>{alt}){end}", re.I)
        _RX_CACHE[key] = (rx_mult_first, rx_mult_last, rx_simple, units)
    return _RX_CACHE[key]


def extract(text: str, lang: Optional[langpack.Lang] = None) -> List[Quantity]:
    # all pack-size mentions found in free text (title, snippet, OCR output)
    lang = lang or langpack.load()
    t = (text or "").lower().replace(" ", " ").replace("×", "x")
    rx_mf, rx_ml, rx_s, units = _compiled(lang)
    out: List[Quantity] = []
    used: List[Tuple[int, int]] = []

    def free(span):
        return all(span[1] <= a or span[0] >= b for a, b in used)

    for rx, mult_first in ((rx_mf, True), (rx_ml, False)):
        for m in rx.finditer(t):
            if not free(m.span()):
                continue
            unit = re.sub(r"\s+", " ", m.group("u").lower())
            dim, factor = units.get(unit, units.get(unit.replace(" ", ""), (None, 1)))
            if dim is None:
                continue
            out.append(Quantity(dim, parse_number(m.group("n")) * factor, int(m.group("m")), m.group(0)))
            used.append(m.span())
    for m in rx_s.finditer(t):
        if not free(m.span()):
            continue
        unit = re.sub(r"\s+", " ", m.group("u").lower())
        dim, factor = units.get(unit, units.get(unit.replace(" ", ""), (None, 1)))
        if dim is None:
            continue
        out.append(Quantity(dim, parse_number(m.group("n")) * factor, 1, m.group(0)))
        used.append(m.span())
    return out


def parse_expected(text: str, lang: Optional[langpack.Lang] = None) -> Optional[Quantity]:
    # pick the most plausible pack size from catalogue text (largest mass/volume wins ties)
    found = extract(text, lang)
    if not found:
        return None
    measured = [q for q in found if q.dim != "count"] or found
    return max(measured, key=lambda q: (q.mult > 1, q.total))


def multipack_hit(text: str, lang: Optional[langpack.Lang] = None) -> bool:
    lang = lang or langpack.load()
    return bool(lang.multipack_rx().search((text or "").lower()))


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.015 * max(a, b), 0.5)


def compare(expected: Optional[Quantity], text: str, lang: Optional[langpack.Lang] = None) -> Tuple[str, str]:
    # compare the expected pack size with whatever the candidate text claims
    if expected is None:
        return "unknown", "no expected quantity"
    found = extract(text, lang)
    marker = multipack_hit(text, lang)
    if marker and expected.mult == 1:
        return "multipack", "multipack marker"
    same = [q for q in found if q.dim == expected.dim]
    for q in same:
        if _close(q.total, expected.total):
            if expected.mult == 1 and q.mult > 1 and not _close(q.unit_size, expected.total):
                continue
            return "match", str(q)
    if same:
        if expected.mult == 1 and any(q.mult > 1 and _close(q.unit_size, expected.total) for q in same):
            return "multipack", "; ".join(str(q) for q in same)
        return "mismatch", "; ".join(str(q) for q in same)
    return "unknown", ""
