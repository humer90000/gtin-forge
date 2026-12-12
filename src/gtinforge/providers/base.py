# provider plugin interface
from __future__ import annotations

from typing import List, Optional

from ..config import Config, ProviderCfg
from ..fetch import Fetcher, Request, Response
from ..models import Candidate, Item
from ..quantity import extract

TIERS = ("barcode", "barcode_brand", "title_qty")


class ProviderError(RuntimeError):
    # fatal provider problem (bad key, forbidden): stops the run instead of burning retries
    pass


def build_query(item: Item, tier: str) -> str:
    if tier == "barcode":
        return item.display
    if tier == "barcode_brand":
        return f"{item.display} {item.brand}".strip()
    qty = item.qty_text or ""
    title = item.title or ""
    if qty and not extract(title):
        title = f"{title} {qty}"
    return title.strip()


class Provider:
    name = "base"
    #: tiers this provider understands; others are skipped without cost
    tiers = TIERS

    def __init__(self, cfg: ProviderCfg, config: Config):
        self.cfg, self.config = cfg, config

    # -- to override -----------------------------------------------------------------------
    def preflight(self) -> None:
        # called once at start-up: raise ProviderError for missing keys etc. (fail fast)
        pass

    def request(self, item: Item, tier: str) -> Optional[Request]:
        raise NotImplementedError

    def parse(self, item: Item, tier: str, resp: Response) -> List[Candidate]:
        raise NotImplementedError

    # -- shared ----------------------------------------------------------------------------
    @property
    def cost(self) -> float:
        return self.cfg.cost_per_call

    def api_key(self) -> str:
        return self.config.secret(self.cfg.api_key_env)

    def supports(self, tier: str) -> bool:
        return tier in self.tiers

    def search(self, item: Item, tier: str, fetcher: Fetcher) -> List[Candidate]:
        if not self.supports(tier):
            return []
        req = self.request(item, tier)
        if req is None:
            return []
        resp = fetcher.fetch(req, provider=self.name, kind="search", cost=self.cost, gtin=item.gtin,
                             max_bytes=2_000_000)
        if resp.status in (401, 403):
            raise ProviderError(f"{self.name}: HTTP {resp.status} - check the API key / plan")
        if resp.status != 200:
            return []
        try:
            cands = self.parse(item, tier, resp)
        except (ValueError, KeyError, TypeError):
            return []
        for i, c in enumerate(cands):
            c.provider, c.tier = self.name, tier
            c.rank = c.rank or i + 1
        return cands
