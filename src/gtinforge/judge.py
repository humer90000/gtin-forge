# second opinion for the gray zone only, everything cheaper has already had its say
from __future__ import annotations

import base64
import csv
import json
import random
import re
from typing import Dict, List, Tuple

from . import images
from .config import Config
from .fetch import Fetcher, Request
from .models import Evaluated, Item, Verdict

Shortlist = List[Tuple[Evaluated, bytes]]

PROMPT = """You verify product photos for a retail catalogue.
Expected product - barcode: {gtin}; title: "{title}"; brand: "{brand}"; pack size: "{qty}".
Candidate images are numbered 0..{last} in the order given.
Decide whether ONE image shows exactly this product: same brand, same variant/flavour, same pack size
(a single unit unless the expected pack size says otherwise), a clean product photo without watermark.
If no image qualifies answer null. Reply with JSON only:
{{"best": <index or null>, "same_product": "yes"|"no"|"unsure", "reason": "<max 15 words>"}}"""


class Judge:
    kind = "none"

    def preflight(self) -> None:
        # fail fast on missing credentials
        pass

    def judge(self, item: Item, shortlist: Shortlist, fetcher: Fetcher) -> Verdict:
        return Verdict("unsure", None, "judge disabled")


class RemoteJudge(Judge):
    kind = "remote"

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.jc = cfg.judge

    def preflight(self) -> None:
        from .providers.base import ProviderError
        if not self.jc.endpoint or not self.jc.model:
            raise ProviderError("judge: endpoint and model must be set for kind: remote")
        if not self.cfg.secret(self.jc.api_key_env):
            raise ProviderError(f"judge: environment variable {self.jc.api_key_env} is not set")

    def build_request(self, item: Item, shortlist: Shortlist) -> Request:
        content = []
        for ev, data in shortlist:
            jpg = images.as_jpeg(images.decode(data), self.jc.image_px)
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                         "data": base64.b64encode(jpg).decode()}})
        content.append({"type": "text", "text": PROMPT.format(
            gtin=item.display, title=item.title, brand=item.brand or "unknown",
            qty=item.qty_text or "unknown", last=len(shortlist) - 1)})
        body = {"model": self.jc.model, "max_tokens": 160, "messages": [{"role": "user", "content": content}]}
        hdrs = dict(self.jc.headers)
        hdrs["x-api-key"] = self.cfg.secret(self.jc.api_key_env)
        hdrs["content-type"] = "application/json"
        return Request(self.jc.endpoint, "POST", hdrs, json.dumps(body, sort_keys=True).encode())

    @staticmethod
    def parse_reply(text: str, n: int) -> Verdict:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return Verdict("unsure", None, "unparseable reply")
        try:
            d = json.loads(m.group(0))
        except ValueError:
            return Verdict("unsure", None, "unparseable reply")
        ans = str(d.get("same_product", "unsure")).lower()
        best = d.get("best")
        if ans == "yes" and isinstance(best, int) and 0 <= best < n:
            return Verdict("yes", best, str(d.get("reason", ""))[:120])
        if ans == "no" or (ans == "yes" and best is None):
            return Verdict("no", None, str(d.get("reason", ""))[:120])
        return Verdict("unsure", None, str(d.get("reason", ""))[:120])

    def judge(self, item: Item, shortlist: Shortlist, fetcher: Fetcher) -> Verdict:
        req = self.build_request(item, shortlist)
        r = fetcher.fetch(req, provider="judge", kind="judge", cost=self.jc.cost_per_call, gtin=item.gtin,
                          max_bytes=200_000)
        if r.status != 200:
            return Verdict("unsure", None, f"judge HTTP {r.status}")
        text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
        v = self.parse_reply(text, len(shortlist))
        v.cost = self.jc.cost_per_call
        return v


class SimulatedJudge(Judge):
    # demo only: a noisy fake judge that peeks at the truth file and is right `accuracy` of the time
    # so the demo can show judge share/cost accounting offline. use kind: remote for real runs
    kind = "simulated"

    def __init__(self, cfg: Config):
        self.cfg = cfg
        o = cfg.judge.options
        self.accuracy = float(o.get("accuracy", 0.9))
        self.seed = int(o.get("seed", 7))
        self.truth: Dict[str, set] = {}
        p = cfg.resolve(str(o.get("truth", "truth.csv")))
        if p.exists():
            from .gtin import parse
            with p.open(encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    g = parse(r["barcode"])
                    if g.ok:
                        self.truth[g.value] = {k for k in (r.get("correct_key") or "").split("|") if k}

    def judge(self, item: Item, shortlist: Shortlist, fetcher: Fetcher) -> Verdict:
        rng = random.Random(f"{self.seed}:{item.gtin}")
        correct = self.truth.get(item.gtin, set())
        idx = next((i for i, (ev, _) in enumerate(shortlist) if ev.cand.key in correct), None)
        right = rng.random() < self.accuracy
        if idx is not None:
            v = Verdict("yes", idx, "simulated") if right else Verdict("no", None, "simulated miss")
        else:
            v = Verdict("no", None, "simulated") if right else Verdict("yes", 0, "simulated false positive")
        v.cost = self.cfg.judge.cost_per_call
        fetcher.store.spend("judge", "judge", v.cost, item.gtin)
        return v


def make_judge(cfg: Config) -> Judge:
    if cfg.judge.kind == "remote":
        return RemoteJudge(cfg)
    if cfg.judge.kind == "simulated":
        return SimulatedJudge(cfg)
    return Judge()
