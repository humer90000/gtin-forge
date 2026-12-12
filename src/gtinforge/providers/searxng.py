# self-hosted SearXNG (free, no per-query cost). Needs ``format=json`` enabled in its settings
from __future__ import annotations

import urllib.parse
from typing import List, Optional

from ..fetch import Request, Response
from ..models import Candidate, Item
from ..textnorm import domain_of
from .base import Provider, ProviderError, build_query


class SearxngProvider(Provider):
    name = "searxng"

    def preflight(self) -> None:
        if not self.cfg.base_url:
            raise ProviderError("searxng: providers.searxng.base_url is required")

    def request(self, item: Item, tier: str) -> Optional[Request]:
        q = build_query(item, tier)
        if not q:
            return None
        qs = urllib.parse.urlencode({"q": q, "format": "json", "categories": "images", "language": self.cfg.hl})
        return Request(f"{self.cfg.base_url.rstrip('/')}/search?{qs}", headers={"Accept": "application/json"})

    def parse(self, item: Item, tier: str, resp: Response) -> List[Candidate]:
        out: List[Candidate] = []
        for i, r in enumerate(resp.json().get("results", [])[: self.cfg.num]):
            url = r.get("img_src")
            if not url or url.startswith("data:"):
                continue
            out.append(Candidate(url=url, page_url=r.get("url", ""), domain=domain_of(r.get("url", "")),
                                 title=r.get("title", ""), snippet=r.get("content", ""), rank=i + 1))
        return out
