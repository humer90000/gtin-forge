# evidence-based candidate scoring
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import barcode_reader, images, langpack, ocr, quantity, textnorm
from . import gtin as gtinmod
from .config import Config
from .fetch import CacheMiss, Fetcher, RobotsGuard, Request, TransportError, UnsafeURL
from .models import Candidate, Evaluated, Item
from .pagecheck import find_gtins

DEFAULT_WEIGHTS: Dict[str, float] = {
    "gtin_page": 5.0,        # exact GTIN present in the product page structured data
    "gtin_record": 4.0,      # provider found the record by exact GTIN lookup
    "gtin_text": 3.5,        # exact GTIN present in title/url
    "title_sim": 3.0,
    "brand": 1.0,            # +1 hit / -1 miss / 0 unknown
    "variant_swap": -1.5,    # a distinctive word of ours is missing AND the listing has another one ("Gold" vs "Organic")
    "qty_text": 2.0,         # pack size stated in the listing text agrees
    "qty_conflict": -2.5,    # (only for GTIN-keyed records) listing text disagrees
    "domain_white": 1.5,
    "consensus": 1.0,        # independent domains serving a visually identical image (max 2)
    "packshot": 1.0,         # -1..+1 clean-product-on-plain-background likeness
    "sharp_bad": -1.0,
    "ocr_qty_match": 2.0,    # pack size read from the image itself (OCR)
    "ocr_qty_mismatch": -3.0,
    "rank_top": 0.3,
    "res_good": 0.3,
}
PRE_MIN_Z = -2.5           # below this a candidate is not worth downloading


def sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))


@dataclass
class ItemRes:
    # mutable evaluation state of one item across cascade steps
    evs: Dict[str, Evaluated] = field(default_factory=dict)
    image_bytes: Dict[str, bytes] = field(default_factory=dict)   # kept only for the few evaluated images


class Evaluator:
    def __init__(self, cfg: Config, fetcher: Fetcher, robots: Optional[RobotsGuard] = None):
        self.cfg, self.fetcher, self.robots = cfg, fetcher, robots
        self.lang = langpack.load(cfg.language.packs)
        self.w = {**DEFAULT_WEIGHTS, **cfg.scoring.weights}
        self.bias = cfg.scoring.bias
        self.white = set(cfg.domains.whitelist)
        self.black = set(cfg.domains.blacklist)
        self._wm = re.compile(r"(?<![a-z])(" + "|".join(re.escape(w) for w in cfg.domains.watermark_words) + r")(?![a-z])") \
            if cfg.domains.watermark_words else None

    # helpers
    def _watermarked(self, text: str) -> bool:
        if not text or not self.cfg.domains.watermark_words:
            return False
        if self._wm and self._wm.search(text):
            return True
        from difflib import SequenceMatcher
        toks = re.findall(r"[a-z0-9]{4,}", text)
        words = {w.replace(" ", "") for w in self.cfg.domains.watermark_words}
        joined = toks + [a + b for a, b in zip(toks, toks[1:])]
        return any(len(w) >= 5 and SequenceMatcher(None, t, w).ratio() >= 0.8 for t in joined for w in words)

    def _domain_in(self, domain: str, group: set) -> bool:
        return any(domain == d or domain.endswith("." + d) for d in group)

    def score(self, ev: Evaluated) -> float:
        z = self.bias + sum(self.w.get(k, 0.0) * v for k, v in ev.features.items())
        return round(sigmoid(z), 4)

    def pre_z(self, ev: Evaluated) -> float:
        return self.bias + sum(self.w.get(k, 0.0) * v for k, v in ev.features.items())

    # -- stage A: text only (free) -------------------------------------------------------
    def _too_small(self, w: int, h: int) -> bool:
        sc = self.cfg.scoring
        return max(w, h) < sc.min_side_px or min(w, h) < sc.min_short_px

    def text_stage(self, item: Item, cand: Candidate, expected: Optional[quantity.Quantity]) -> Evaluated:
        ev = Evaluated(cand)
        f = ev.features
        text = textnorm.join_nonempty([cand.title, cand.snippet])
        cand.domain = cand.domain or textnorm.domain_of(cand.page_url or cand.url)
        if self._domain_in(cand.domain, self.black):
            ev.vetoes.append("blacklisted_domain")
        sim = textnorm.title_similarity(textnorm.join_nonempty([item.brand, item.title]), text, self.lang) if text else 0.0
        ev.notes["title_sim"] = sim
        if cand.title:
            missing, extra = textnorm.token_diff(textnorm.join_nonempty([item.brand, item.title]), cand.title, self.lang)
            extra = [t for t in extra if t not in textnorm.fold(cand.domain)]
            swap = min(len(missing), len(extra), 2)
            if swap:
                f["variant_swap"] = float(swap)
                ev.notes["swap"] = [missing[:2], extra[:2]]
        f["title_sim"] = sim * sim      # squared: 0.68 ("missing one distinctive word") must weigh far less than 0.95
        bh = textnorm.brand_hit(item.brand, text, cand.domain, lang=self.lang)
        f["brand"] = 0.0 if bh is None else (1.0 if bh else -1.0)
        if cand.gtin_record:
            f["gtin_record"] = 1.0
        digits = re.sub(r"\D", "", cand.url + " " + text)
        if item.display and item.display in digits and len(item.display) >= 8:
            f["gtin_text"] = 1.0
        if self._domain_in(cand.domain, self.white):
            f["domain_white"] = 1.0
        if cand.rank == 1:
            f["rank_top"] = 1.0
        verdict, detail = quantity.compare(expected, text, self.lang)
        ev.notes["qty_text"] = [verdict, detail]
        if verdict == "match":
            f["qty_text"] = 1.0
        elif verdict in ("mismatch", "multipack"):
            if cand.gtin_record:
                f["qty_conflict"] = 1.0
            else:
                ev.vetoes.append("qty_mismatch" if verdict == "mismatch" else "multipack")
        if cand.width and cand.height:
            if self._too_small(cand.width, cand.height):
                ev.vetoes.append("low_res")
            else:
                f["res_good"] = 1.0
        ev.score = self.score(ev)
        return ev

    # -- stage B: product page (GTIN proof) ----------------------------------------------
    def page_stage(self, item: Item, ev: Evaluated) -> None:
        ev.page_checked = True
        url = ev.cand.page_url
        if not url or not self.cfg.run.fetch_pages or self._domain_in(ev.cand.domain, self.black):
            return
        try:
            if self.robots and not self.robots.allowed(url):
                ev.notes["page"] = "robots_disallow"
                return
            r = self.fetcher.fetch(Request(url), provider="web", kind="page", gtin=item.gtin,
                                   max_bytes=self.cfg.run.max_page_bytes)
        except (TransportError, UnsafeURL, CacheMiss, RuntimeError) as e:
            ev.notes["page"] = f"error:{type(e).__name__}"
            return
        if r.status != 200:
            ev.notes["page"] = f"http_{r.status}"
            return
        gtins, meta = find_gtins(r.text())
        ev.notes["page_gtins"] = sorted(g[-13:] for g in gtins)[:5]
        if item.gtin in gtins:
            ev.features["gtin_page"] = 1.0
        elif gtins and len(gtins) <= 2:
            ev.vetoes.append("gtin_conflict")      # page clearly describes a different product/variant
        if meta.get("name") and not ev.cand.title:
            ev.cand.title = meta["name"]

    # -- stage C: image (bandwidth only) -------------------------------------------------
    def image_stage(self, item: Item, ev: Evaluated, ctx: ItemRes) -> None:
        c = ev.cand
        try:
            if self.robots and not self.robots.allowed(c.url):
                ev.vetoes.append("fetch_blocked")
                return
            r = self.fetcher.fetch(Request(c.url, headers={"Accept": "image/*"}), provider="web", kind="image",
                                   gtin=item.gtin, max_bytes=self.cfg.run.max_image_bytes)
        except (TransportError, UnsafeURL, RuntimeError) as e:
            if isinstance(e, CacheMiss):
                raise
            ev.vetoes.append("fetch_failed")
            return
        if r.status != 200:
            ev.vetoes.append("fetch_failed")
            return
        try:
            im = images.decode(r.body)
        except images.BrokenImage:
            ev.vetoes.append("broken_image")
            return
        info = images.analyze(im)
        ev.image_ok = True
        ev.dhash = info.dhash
        ev.grid = info.grid
        ev.notes["image"] = {"w": info.width, "h": info.height, "sharp": round(info.sharpness, 1),
                             "white_border": round(info.white_border, 2)}
        if self._too_small(info.width, info.height):
            ev.vetoes.append("low_res")
        else:
            ev.features["res_good"] = 1.0
        if info.sharpness < self.cfg.scoring.min_sharpness:
            ev.features["sharp_bad"] = 1.0
        # somebody uploaded a photo of the barcode itself as "front image": useless for a catalogue
        seen = barcode_reader.decode(im)
        if seen and gtinmod.parse(seen).value == item.gtin:
            ev.vetoes.append("barcode_photo")
        ev.features["packshot"] = info.pack_score
        # a picture that came from a record keyed by this exact barcode is allowed to be a real-life photo
        if info.pack_score < self.cfg.scoring.min_packshot and not c.gtin_record:
            ev.vetoes.append("not_packshot")
        ctx.image_bytes[c.url] = r.body

    # -- stage D: cross-site consensus -----------------------------------------------------
    def consensus(self, ctx: ItemRes) -> None:
        live = [e for e in ctx.evs.values() if e.dhash is not None and not e.vetoed]
        for e in live:
            agree = {o.cand.domain for o in live
                     if o is not e and o.cand.domain != e.cand.domain and images.similar(e.dhash, e.grid, o.dhash, o.grid)
                     and (o.notes.get("title_sim", 0.0) >= 0.5 or "gtin_page" in o.features or "gtin_text" in o.features)}
            if agree:
                e.features["consensus"] = float(min(len(agree), 2))
            else:
                e.features.pop("consensus", None)

    # -- stage E: OCR (lazy) -----------------------------------------------------------------
    def ocr_stage(self, item: Item, ev: Evaluated, ctx: ItemRes, expected: Optional[quantity.Quantity]) -> None:
        ev.ocr_done = True
        data = ctx.image_bytes.get(ev.cand.url)
        if not data:
            return
        try:
            im = images.decode(data)
        except images.BrokenImage:
            return
        text = ocr.read_text(im)
        ev.notes["ocr"] = text[:120].replace("\n", " ")
        if self._watermarked(text):
            ev.vetoes.append("watermark")
            return
        verdict, detail = quantity.compare(expected, text, self.lang)
        ev.notes["ocr_qty"] = [verdict, detail]
        if verdict == "match":
            # the same fact must not be counted twice: full credit only when the listing text said nothing
            text_said = (ev.notes.get("qty_text") or ["unknown"])[0]
            ev.features["ocr_qty_match"] = 1.0 if text_said == "unknown" else 0.25
        elif verdict in ("mismatch", "multipack"):
            ev.features["ocr_qty_mismatch"] = 1.0

    # orchestration
    def evaluate(self, item: Item, cands: List[Candidate], ctx: ItemRes) -> List[Evaluated]:
        expected = quantity.parse_expected(item.qty_text or "", self.lang) or \
            quantity.parse_expected(item.title or "", self.lang)
        for c in cands:
            if c.url in ctx.evs or not c.url:
                continue
            ctx.evs[c.url] = self.text_stage(item, c, expected)
        pool = [e for e in ctx.evs.values() if not e.vetoed and not e.image_ok and not e.page_checked]
        pool = [e for e in pool if self.pre_z(e) >= PRE_MIN_Z]
        pool.sort(key=lambda e: -self.pre_z(e))
        already = sum(1 for e in ctx.evs.values() if e.page_checked)
        for ev in pool[: max(0, self.cfg.run.max_candidates_eval - already)]:
            self.page_stage(item, ev)
            if ev.vetoed:
                continue
            if self.pre_z(ev) >= PRE_MIN_Z:
                self.image_stage(item, ev, ctx)
        self.consensus(ctx)
        for e in ctx.evs.values():
            e.score = self.score(e)
        # OCR only when cheaper evidence leaves doubt, and only on the current favourite
        if self.cfg.run.ocr != "off" and ocr.available():
            live = sorted((e for e in ctx.evs.values() if e.image_ok and not e.vetoed),
                          key=lambda e: -e.score)
            if live:
                best = live[0]
                strong = "gtin_page" in best.features or "gtin_record" in best.features
                if not best.ocr_done and best.score >= self.cfg.scoring.reject * 0.5 and \
                        (self.cfg.run.ocr == "always" or not strong):
                    self.ocr_stage(item, best, ctx, expected)
                    self.consensus(ctx)
                    for e in ctx.evs.values():
                        e.score = self.score(e)
        return list(ctx.evs.values())

    # decision
    def decide(self, evs: List[Evaluated]) -> tuple:
        # return (status, best, reason). status: matched | gray | unmatched
        live = sorted((e for e in evs if not e.vetoed and e.image_ok), key=lambda e: -e.score)
        if not evs:
            return "unmatched", None, "no_candidates"
        if not live:
            return "unmatched", None, self._main_veto(evs)
        best = live[0]
        if best.score >= self.cfg.scoring.accept:
            return "matched", best, "confident"
        if best.score >= self.cfg.scoring.reject:
            return "gray", best, "gray_zone"
        return "unmatched", best, "low_confidence"

    def _main_veto(self, evs: List[Evaluated]) -> str:
        ranked = sorted(evs, key=lambda e: -e.notes.get("title_sim", 0.0))
        for e in ranked:
            if e.vetoes:
                if e.notes.get("title_sim", 0.0) >= 0.3 or len(ranked) == 1:
                    return e.vetoes[0]
        if all(e.notes.get("title_sim", 0.0) < 0.3 for e in ranked):
            return "no_relevant_candidates"
        return ranked[0].vetoes[0] if ranked[0].vetoes else "low_confidence"
