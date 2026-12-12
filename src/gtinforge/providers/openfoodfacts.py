# open Food Facts (and sister projects) - free, exact lookup by barcode. Great first cascade step
from __future__ import annotations

import re
import urllib.parse
from typing import List, Optional

from ..fetch import Request, Response
from ..models import Candidate, Item
from ..textnorm import join_nonempty
from .base import Provider


class OpenFoodFactsProvider(Provider):
    name = "openfoodfacts"
    tiers = ("barcode",)
    default_base = "https://world.openfoodfacts.org"

    def request(self, item: Item, tier: str) -> Optional[Request]:
        base = (self.cfg.base_url or self.default_base).rstrip("/")
        fields = "code,product_name,brands,quantity,image_front_url,image_url"
        return Request(f"{base}/api/v2/product/{urllib.parse.quote(item.display)}.json?fields={fields}",
                       headers={"Accept": "application/json"})

    def parse(self, item: Item, tier: str, resp: Response) -> List[Candidate]:
        data = resp.json()
        if data.get("status") != 1:
            return []
        p = data.get("product") or {}
        url = p.get("image_front_url") or p.get("image_url")
        if not url:
            return []
        base = (self.cfg.base_url or self.default_base).rstrip("/")
        page = f"{base}/product/{p.get('code', item.display)}"
        title = join_nonempty([p.get("brands"), p.get("product_name"), p.get("quantity")])
        # the api hands out a 400px thumbnail; the same file name with .full.jpg is the original upload
        full = re.sub(r"\.(?:100|200|400)\.jpg$", ".full.jpg", url)
        urls = [full, url] if full != url else [url]
        return [Candidate(url=u, page_url=page, domain="openfoodfacts.org", title=title, gtin_record=True)
                for u in urls]
