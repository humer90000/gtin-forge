# serper.dev image search (https://serper.dev). Key comes from the env var named in the config
from __future__ import annotations

import json
from typing import List, Optional

from ..fetch import Request, Response
from ..models import Candidate, Item
from ..textnorm import domain_of
from .base import Provider, ProviderError, build_query


class SerperProvider(Provider):
    name = "serper"
    endpoint = "https://google.serper.dev/images"

    def preflight(self) -> None:
        if not self.api_key():
            raise ProviderError(f"serper: environment variable {self.cfg.api_key_env or 'SERPER_API_KEY'} is not set")

    def request(self, item: Item, tier: str) -> Optional[Request]:
        q = build_query(item, tier)
        if not q:
            return None
        body = {"q": q, "gl": self.cfg.gl, "hl": self.cfg.hl, "num": self.cfg.num}
        return Request(self.cfg.base_url or self.endpoint, "POST",
                       {"X-API-KEY": self.api_key(), "Content-Type": "application/json"},
                       json.dumps(body, sort_keys=True).encode())

    def parse(self, item: Item, tier: str, resp: Response) -> List[Candidate]:
        out: List[Candidate] = []
        for r in resp.json().get("images", []):
            url = r.get("imageUrl")
            if not url:
                continue
            out.append(Candidate(
                url=url, page_url=r.get("link", ""), domain=(r.get("domain") or domain_of(r.get("link", ""))).lower(),
                title=r.get("title", ""), width=int(r.get("imageWidth") or 0), height=int(r.get("imageHeight") or 0),
                rank=int(r.get("position") or 0)))
        return out
