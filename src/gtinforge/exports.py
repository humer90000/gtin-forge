# structured outputs: CSV/JSONL results, per-status logs, manifest, Shopify import
from __future__ import annotations

import csv
import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List

from . import __version__
from .config import Config
from .store import Store

COLUMNS = ["barcode", "status", "score", "reason", "decided_by", "title", "brand", "qty_text", "stores",
           "chosen_url", "chosen_key", "image_path", "image_url", "error"]


def _rows(store: Store, cfg: Config) -> List[Dict[str, Any]]:
    base = cfg.output.base_url.rstrip("/")
    rows = []
    for r in store.q("SELECT * FROM items ORDER BY status, gtin"):
        path = r["image_path"] or ""
        rows.append({
            "barcode": r["display"], "status": r["status"], "score": None if r["score"] is None else round(r["score"], 4),
            "reason": r["reason"] or "", "decided_by": r["decided_by"] or "", "title": r["title"] or "",
            "brand": r["brand"] or "", "qty_text": r["qty_text"] or "", "stores": r["n_rows"],
            "chosen_url": r["chosen_url"] or "", "chosen_key": r["chosen_key"] or "", "image_path": path,
            "image_url": f"{base}/{path}" if (base and path) else "", "error": r["error"] or ""})
    return rows


def dump_exports(store: Store, cfg: Config) -> Dict[str, str]:
    out = store.out / "exports"
    out.mkdir(exist_ok=True)
    rows = _rows(store, cfg)
    with (out / "results.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    for st in ("matched", "uncertain", "unmatched"):
        with (out / f"{st}.jsonl").open("w", encoding="utf-8") as f:
            for r in rows:
                if r["status"] == st:
                    d = dict(r)
                    cands = store.cands_for(
                        next(x["gtin"] for x in store.q("SELECT gtin FROM items WHERE display=? LIMIT 1", (r["barcode"],))))
                    d["candidates"] = [{"url": c["url"], "domain": c["domain"], "score": c["score"],
                                        "vetoes": json.loads(c["vetoes_json"] or "[]")} for c in cands[:5]]
                    f.write(json.dumps(d, ensure_ascii=False) + "\n")
    manifest = {
        "tool": "gtin-forge", "version": __version__, "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "config_sha256": hashlib.sha256(json.dumps(cfg.as_dict(), sort_keys=True, default=str).encode()).hexdigest(),
        "counts": store.counts(), "input": store.get_meta("input_stats", {}), "last_run": store.get_meta("last_run", {}),
        "credits_spent": store.spent(),
        "ledger": [dict(r) for r in store.ledger_sum()], "cache": store.cache_stats()}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return {"results.csv": str(out / "results.csv"), "manifest.json": str(out / "manifest.json")}


def write_shopify(store: Store, cfg: Config, path: Path | None = None) -> Path:
    # minimal Shopify product-image import (match on barcode via your own handle mapping)
    path = path or store.out / "exports" / "shopify_images.csv"
    base = cfg.output.base_url.rstrip("/")
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Variant Barcode", "Image Src", "Image Position", "Image Alt Text"])
        for r in store.q("SELECT display,title,image_path FROM items WHERE status='matched' AND image_path<>''"):
            w.writerow([r["display"], f"{base}/{r['image_path']}" if base else r["image_path"], 1, r["title"]])
    return path
