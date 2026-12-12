# language-agnostic text normalisation and fuzzy title comparison
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Iterable, List, Optional

from . import langpack, quantity

_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "j", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya", "є": "e", "і": "i", "ї": "i",
    "ґ": "g", "ђ": "dj", "ј": "j", "љ": "lj", "њ": "nj", "ћ": "c", "џ": "dz",
}
_EXTRA = {"ß": "ss", "ø": "o", "æ": "ae", "œ": "oe", "ł": "l", "đ": "dj", "ı": "i"}


def fold(text: str) -> str:
    # lower-case, transliterate Cyrillic, strip diacritics and punctuation
    t = (text or "").lower()
    t = "".join(_CYR.get(c, _EXTRA.get(c, c)) for c in t)
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^a-z0-9%]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def strip_qty(text: str, lang: Optional[langpack.Lang] = None) -> str:
    lang = lang or langpack.load()
    rx_mf, rx_ml, rx_s, _ = quantity._compiled(lang)
    t = (text or "").lower().replace("×", "x")
    for rx in (rx_mf, rx_ml, rx_s):
        t = rx.sub(" ", t)
    return t


def tokens(text: str, lang: Optional[langpack.Lang] = None, drop_quantities: bool = True) -> List[str]:
    lang = lang or langpack.load()
    if drop_quantities:
        text = strip_qty(text, lang)
    return [t for t in fold(text).split() if t and t not in lang.stopwords and len(t) > 1]


def _tok_match(a: str, b: str) -> bool:
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) >= 3 and len(long_) >= len(short) + 2 and long_.startswith(short):
        return True                      # abbreviation: "oliv" -> "olive", "redw" -> "redwater"
    if len(a) >= 5 and len(b) >= 5 and a[:5] == b[:5]:
        return True
    return len(a) >= 4 and len(b) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.86


def title_similarity(expected: str, candidate: str, lang: Optional[langpack.Lang] = None) -> float:
    # weighted containment of the expected title's tokens in the candidate (0..1)
    exp = tokens(expected, lang)
    cand = tokens(candidate, lang)
    if not exp or not cand:
        return 0.0
    num = den = 0.0
    for t in exp:
        w = min(len(t), 8)
        den += w
        if any(_tok_match(t, c) for c in cand):
            num += w
    containment = num / den if den else 0.0
    matched = sum(1 for c in cand if any(_tok_match(c, t) for t in exp))
    precision = matched / len(cand)
    return round(0.9 * containment + 0.1 * precision, 4)


def token_diff(expected: str, candidate: str, lang: Optional[langpack.Lang] = None):
    # (expected tokens missing from candidate, candidate tokens absent from expected) - alphabetic only
    exp = [t for t in tokens(expected, lang) if t.isalpha() and len(t) >= 3]
    cand = [t for t in tokens(candidate, lang) if t.isalpha() and len(t) >= 3]
    missing = [t for t in exp if not any(_tok_match(t, c) for c in cand)]
    extra = [c for c in cand if not any(_tok_match(c, t) for t in exp)]
    return missing, extra


def brand_hit(brand: str, *haystacks: str, lang: Optional[langpack.Lang] = None) -> Optional[bool]:
    # true/False if the brand is (not) mentioned; None when no brand is known
    bt = tokens(brand or "", lang, drop_quantities=False)
    if not bt:
        return None
    hay: List[str] = []
    for h in haystacks:
        hay += fold(h or "").split()
    return all(any(_tok_match(b, h) for h in hay) for b in bt)


def domain_of(url: str) -> str:
    m = re.match(r"^[a-z][a-z0-9+.-]*://([^/:?#]+)", url or "", re.I)
    host = (m.group(1) if m else "").lower()
    return host[4:] if host.startswith("www.") else host


def join_nonempty(parts: Iterable[Optional[str]], sep: str = " ") -> str:
    return sep.join(p.strip() for p in parts if p and p.strip())
