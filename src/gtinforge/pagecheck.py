# extract GTINs from a product page (JSON-LD, microdata, labelled text). Strongest evidence we have
from __future__ import annotations

import html as htmllib
import json
import re
from typing import Any, Dict, Set, Tuple

from .gtin import parse as parse_gtin

_LD = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
_ITEMPROP = re.compile(r'itemprop=["\'](?:gtin\d*|ean|upc)["\'][^>]*?(?:content=["\'](\d{8,14})["\']|>\s*(\d{8,14})\s*<)', re.I)
_LABELLED = re.compile(r"(?:\bean\b|\bgtin\d{0,2}\b|\bupc\b|barcode|bar code|штрих[- ]?код)[^0-9]{0,15}(\d{8,14})", re.I)


def _walk(node: Any, out: Set[str], meta: Dict[str, Any]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            kl = str(k).lower()
            if kl.startswith("gtin") or kl in ("ean", "upc"):
                for val in (v if isinstance(v, list) else [v]):
                    g = parse_gtin(val)
                    if g.ok:
                        out.add(g.value)
            elif kl == "name" and isinstance(v, str) and "name" not in meta:
                meta["name"] = v
            else:
                _walk(v, out, meta)
    elif isinstance(node, list):
        for x in node:
            _walk(x, out, meta)


def find_gtins(html_text: str) -> Tuple[Set[str], Dict[str, Any]]:
    # return (canonical GTIN-14 set found on the page, extra metadata such as product name)
    found: Set[str] = set()
    meta: Dict[str, Any] = {}
    for block in _LD.findall(html_text or ""):
        try:
            _walk(json.loads(htmllib.unescape(block).strip()), found, meta)
        except (ValueError, TypeError):
            continue
    for m in _ITEMPROP.finditer(html_text or ""):
        g = parse_gtin(m.group(1) or m.group(2))
        if g.ok:
            found.add(g.value)
    for m in _LABELLED.finditer(html_text or ""):
        g = parse_gtin(m.group(1))
        if g.ok:
            found.add(g.value)
    return found, meta
