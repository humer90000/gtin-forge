# your own supplier / manufacturer feed (CSV or JSONL) as a zero-cost first cascade step
from __future__ import annotations

import csv
import json
from typing import Dict, List, Optional

from ..gtin import parse as parse_gtin
from ..fetch import Fetcher
from ..models import Candidate, Item
from ..textnorm import domain_of
from .base import Provider, ProviderError


class LocalFeedProvider(Provider):
    name = "localfeed"
    tiers = ("barcode",)

    def __init__(self, cfg, config):
        super().__init__(cfg, config)
        self._index: Optional[Dict[str, List[dict]]] = None

    def preflight(self) -> None:
        p = self.config.resolve(str(self.cfg.options.get("path", "")))
        if not p.exists():
            raise ProviderError(f"localfeed: feed file not found: {p}")

    def _load(self) -> Dict[str, List[dict]]:
        if self._index is not None:
            return self._index
        o = self.cfg.options
        p = self.config.resolve(str(o["path"]))
        bc, uc = o.get("barcode_col", "barcode"), o.get("url_col", "image_url")
        rows = []
        if p.suffix.lower() in (".jsonl", ".ndjson"):
            rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
        else:
            with p.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
        idx: Dict[str, List[dict]] = {}
        for r in rows:
            g = parse_gtin(r.get(bc))
            if g.ok and r.get(uc):
                idx.setdefault(g.value, []).append(r)
        self._index = idx
        return idx

    def search(self, item: Item, tier: str, fetcher: Fetcher) -> List[Candidate]:
        if not self.supports(tier):
            return []
        o = self.cfg.options
        out = []
        for i, r in enumerate(self._load().get(item.gtin, [])):
            page = r.get(o.get("page_col", "url"), "") or ""
            out.append(Candidate(url=r[o.get("url_col", "image_url")], provider=self.name, tier=tier,
                                 page_url=page, domain=domain_of(r[o.get("url_col", "image_url")]),
                                 title=r.get(o.get("title_col", "name"), "") or "", rank=i + 1, gtin_record=True))
        return out
