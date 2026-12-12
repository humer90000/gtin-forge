# read a catalogue file (CSV/TSV/JSONL/XLSX), validate barcodes, collapse duplicates
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from . import barcode_reader, gtin as gtinmod
from .config import Config


class CatalogError(ValueError):
    pass


def read_rows(path: Path, delimiter: str = "", encoding: str = "utf-8-sig") -> Iterable[Dict[str, Any]]:
    if not path.exists():
        raise CatalogError(f"input file not found: {path}")
    suf = path.suffix.lower()
    if suf in (".jsonl", ".ndjson"):
        with path.open(encoding=encoding) as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)
        return
    if suf in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError as e:
            raise CatalogError("reading .xlsx needs `pip install openpyxl` (or export to CSV)") from e
        ws = openpyxl.load_workbook(path, read_only=True, data_only=True).active
        it = ws.iter_rows(values_only=True)
        head = [str(h) for h in next(it)]
        for row in it:
            yield dict(zip(head, row))
        return
    with path.open(encoding=encoding, newline="") as f:
        sample = f.read(8192)
        f.seek(0)
        delim = delimiter
        if not delim:
            try:
                delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delim = ","
        yield from csv.DictReader(f, delimiter=delim)


def _most_common(values: List[str]) -> str:
    vals = [v.strip() for v in values if v and str(v).strip()]
    if not vals:
        return ""
    c = Counter(vals).most_common()
    top = [v for v, n in c if n == c[0][1]]
    return max(top, key=len)


def _read_picture(cfg: Config, ref: str, cache: Dict[str, Any]) -> Any:
    # path of a barcode picture -> decoded code or None. Pictures are decoded once per path.
    if ref in cache:
        return cache[ref]
    base = cfg.resolve(cfg.input.image_dir) if cfg.input.image_dir else cfg.resolve(cfg.input.path).parent
    p = Path(ref)
    if not p.is_absolute():
        p = base / p
    code = barcode_reader.decode(p) if p.exists() else None
    cache[ref] = code
    return code


def _pick_code(cfg: Config, row: Dict[str, Any], cols: Dict[str, str], pics: Dict[str, Any], stats: Dict[str, int]):
    # one barcode per row: digits, or the picture, never both counted twice
    raw = row.get(cols["barcode"])
    ref = row.get(cols.get("barcode_image", ""))
    ref = str(ref).strip() if ref not in (None, "") else ""
    if not ref and barcode_reader.is_image_ref(raw):      # the barcode column holds a picture path
        ref, raw = str(raw).strip(), None
    g_text = gtinmod.parse(raw) if raw not in (None, "") and str(raw).strip() else None
    if not ref:
        return (g_text or gtinmod.parse(raw)), "text"
    pic = _read_picture(cfg, ref, pics)
    g_pic = gtinmod.parse(pic) if pic else None
    if g_pic is None:
        stats["picture_unreadable"] += 1
        if g_text is not None:
            return g_text, "text"
        return gtinmod.Gtin(False, ref, reason="picture_unreadable"), "picture"
    if g_text is None or not g_text.ok:
        stats["from_picture"] += 1
        return g_pic, "picture"
    if g_text.value == g_pic.value:
        stats["text_and_picture_same"] += 1
        return g_text, "both"
    stats["text_picture_conflict"] += 1
    return (g_pic, "picture") if cfg.input.on_conflict == "picture" else (g_text, "text")


def make_items(cfg: Config) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    cols = cfg.input.columns
    path = cfg.resolve(cfg.input.path)
    groups: Dict[str, Dict[str, list]] = {}
    invalid: List[Dict[str, Any]] = []
    stats = {"rows": 0, "invalid": 0, "duplicates_merged": 0, "unique_valid": 0, "restricted": 0, "zero_padded": 0,
             "from_picture": 0, "text_and_picture_same": 0, "text_picture_conflict": 0, "picture_unreadable": 0}
    pics: Dict[str, Any] = {}
    for i, row in enumerate(read_rows(path, cfg.input.delimiter, cfg.input.encoding), start=2):
        stats["rows"] += 1
        if cols["barcode"] not in row:
            raise CatalogError(f"column '{cols['barcode']}' not found in {path.name}; found: {sorted(row)[:12]}")
        g, source = _pick_code(cfg, row, cols, pics, stats)
        get = lambda k: ("" if row.get(cols.get(k, "")) is None else str(row.get(cols.get(k, ""), "")).strip())
        if not g.ok:
            stats["invalid"] += 1
            key = "invalid:" + hashlib.sha1(f"{g.raw}|{i}".encode()).hexdigest()[:12]
            invalid.append({"gtin": key, "display": g.raw, "title": get("title"), "brand": get("brand"),
                            "qty_text": get("quantity"), "status": "invalid", "reason": g.reason,
                            "extra": {"row": i}})
            continue
        if g.reason == "zero_padded":
            stats["zero_padded"] += 1
        grp = groups.setdefault(g.value, {"g": g, "title": [], "brand": [], "qty": [], "price": [], "store": [], "src": set()})
        grp["src"].add(source)
        grp["title"].append(get("title"))
        grp["brand"].append(get("brand"))
        grp["qty"].append(get("quantity"))
        grp["price"].append(get("price"))
        grp["store"].append(get("store"))
    items: List[Dict[str, Any]] = []
    for value, grp in groups.items():
        g = grp["g"]
        n = len(grp["title"])
        stats["duplicates_merged"] += n - 1
        alt = sorted({t for t in grp["title"] if t})[:6]
        status, reason = "pending", ""
        if g.restricted and cfg.run.skip_restricted:
            status, reason = "skipped", "restricted_code"
            stats["restricted"] += 1
        items.append({
            "gtin": value, "display": g.display, "title": _most_common(grp["title"]),
            "brand": _most_common(grp["brand"]), "qty_text": _most_common(grp["qty"]),
            "n_rows": n, "weight": float(n), "status": status, "reason": reason,
            "extra": {"alt_titles": alt, "prices": [p for p in grp["price"] if p][:6],
                      "stores": [s for s in grp["store"] if s][:6], "country": g.country,
                      "code_from": sorted(grp["src"])}})
    stats["unique_valid"] = len(items)
    return items + invalid, stats
