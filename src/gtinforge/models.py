# plain data containers shared by the pipeline, providers and reports
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Item:
    gtin: str                  # canonical 14-digit key
    display: str               # natural-length barcode (8/12/13/14 digits)
    title: str = ""
    brand: str = ""
    qty_text: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)
    n_rows: int = 1
    weight: float = 1.0

    @property
    def search_title(self) -> str:
        return self.title


@dataclass
class Candidate:
    url: str                   # image URL
    provider: str = ""
    tier: str = ""
    page_url: str = ""
    domain: str = ""
    title: str = ""
    snippet: str = ""
    width: int = 0
    height: int = 0
    rank: int = 0
    gtin_record: bool = False  # provider found it by exact GTIN lookup (e.g. Open Food Facts)

    @property
    def key(self) -> str:
        # short stable id of the image URL (used by truth files / manual review)
        return hashlib.sha1(self.url.encode()).hexdigest()[:12]


@dataclass
class Evaluated:
    cand: Candidate
    features: Dict[str, float] = field(default_factory=dict)
    vetoes: List[str] = field(default_factory=list)
    score: float = 0.0
    dhash: Optional[int] = None
    grid: tuple = ()
    notes: Dict[str, Any] = field(default_factory=dict)
    image_ok: bool = False
    page_checked: bool = False
    ocr_done: bool = False

    @property
    def vetoed(self) -> bool:
        return bool(self.vetoes)


@dataclass
class Verdict:
    # what the optional judge said about one uncertain item
    answer: str = "unsure"     # yes | no | unsure
    choice: Optional[int] = None
    reason: str = ""
    cost: float = 0.0
