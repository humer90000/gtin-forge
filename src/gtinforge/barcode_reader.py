# read EAN-13 / UPC-A / EAN-8 from a picture of a barcode (no zbar needed, just Pillow + numpy)
from __future__ import annotations

import io
from collections import Counter
from pathlib import Path
from typing import List, Optional, Tuple, Union

import numpy as np
from PIL import Image

from . import gtin as gtinmod

L_CODE = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"]
G_CODE = ["0100111", "0110011", "0011011", "0100001", "0011101", "0111001", "0000101", "0010001", "0001001", "0010111"]
R_CODE = ["1110010", "1100110", "1101100", "1000010", "1011100", "1001110", "1010000", "1000100", "1001000", "1110100"]
FIRST = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff")


def _runs_of(bits: str) -> Tuple[int, ...]:
    out, cur, n = [], bits[0], 0
    for b in bits:
        if b == cur:
            n += 1
        else:
            out.append(n)
            cur, n = b, 1
    out.append(n)
    return tuple(out)


# every digit is 4 runs (bar/space widths adding up to 7 modules)
_PAT = []
for _tag, _tbl in (("L", L_CODE), ("G", G_CODE), ("R", R_CODE)):
    for _d, _bits in enumerate(_tbl):
        _PAT.append((_tag, _d, np.array(_runs_of(_bits), dtype=float)))


def _digit(runs: np.ndarray, sides: str) -> Optional[Tuple[str, int]]:
    # runs: 4 widths in pixels, best matching pattern wins
    tot = runs.sum()
    if tot <= 0:
        return None
    r = runs * 7.0 / tot
    best, best_err = None, 9.9
    for tag, d, p in _PAT:
        if tag not in sides:
            continue
        err = float(((r - p) ** 2).sum())
        if err < best_err:
            best, best_err = (tag, d), err
    if best is None or best_err > 1.6:
        return None
    return best


def _try_at(runs: np.ndarray, i: int, n_side: int) -> Optional[str]:
    # runs[i] must be the first black bar of the start guard
    need = 3 + n_side * 4 + 5 + n_side * 4 + 3
    if i + need > len(runs):
        return None
    seg = runs[i:i + need].astype(float)
    mod = seg.sum() / (95 if n_side == 6 else 67)
    if mod < 0.8:
        return None
    # guards should be 1 module wide
    guards = list(seg[:3]) + list(seg[3 + n_side * 4:3 + n_side * 4 + 5]) + list(seg[-3:])
    if max(guards) > 2.2 * mod or min(guards) < 0.35 * mod:
        return None
    pos = 3
    left, kinds = [], ""
    for _ in range(n_side):
        got = _digit(seg[pos:pos + 4], "LG" if n_side == 6 else "L")
        if got is None:
            return None
        kinds += got[0]
        left.append(got[1])
        pos += 4
    pos += 5
    right = []
    for _ in range(n_side):
        got = _digit(seg[pos:pos + 4], "R")
        if got is None:
            return None
        right.append(got[1])
        pos += 4
    if n_side == 4:
        code = "".join(map(str, left + right))
    else:
        if kinds not in FIRST:
            return None
        code = str(FIRST.index(kinds)) + "".join(map(str, left + right))
    return code if gtinmod.checksum_ok(code) else None


def _scan_line(line: np.ndarray) -> List[str]:
    found: List[str] = []
    if line.max() - line.min() < 40:
        return found
    thresholds = [(line.max() + line.min()) / 2.0]
    win = max(25, len(line) // 5)
    ker = np.ones(win) / win
    thresholds.append(np.convolve(np.pad(line, win // 2, mode="edge"), ker, mode="valid")[:len(line)])
    for th in thresholds:
        black = line < th
        edges = np.flatnonzero(np.diff(black.astype(np.int8))) + 1
        bounds = np.concatenate(([0], edges, [len(line)]))
        runs = np.diff(bounds)
        colour = black[bounds[:-1]]
        for i in range(len(runs)):
            if not colour[i]:
                continue
            for n_side in (6, 4):
                code = _try_at(runs, i, n_side)
                if code:
                    found.append(code)
    return found


def _scan_image(g: np.ndarray, nrows: int = 17) -> List[str]:
    h = g.shape[0]
    found: List[str] = []
    for frac in np.linspace(0.1, 0.9, nrows):
        y = int(frac * (h - 1))
        band = g[max(0, y - 1):y + 2].mean(axis=0)
        for line in (band, band[::-1]):
            found.extend(_scan_line(line))
    return found


def _prep(im: Image.Image) -> np.ndarray:
    im = im.convert("L")
    w = im.width
    if w < 500:
        im = im.resize((w * 3, im.height * 3), Image.BICUBIC)
    elif w > 2200:
        k = 2200 / w
        im = im.resize((2200, max(1, int(im.height * k))), Image.LANCZOS)
    return np.asarray(im, dtype=float)


def decode(src: Union[str, Path, bytes, Image.Image]) -> Optional[str]:
    # returns the digits of the barcode in the picture, or None if nothing readable is found.
    # Only codes with a valid check digit are ever returned.
    try:
        if isinstance(src, Image.Image):
            im = src
        elif isinstance(src, bytes):
            im = Image.open(io.BytesIO(src))
        else:
            im = Image.open(src)
        im.load()
    except Exception:
        return None
    base = _prep(im)
    found: List[str] = []
    for k in (0, 1):                   # upright, then rotated by 90 for vertical codes
        g = base if k == 0 else np.rot90(base)
        found = _scan_image(g)
        if found:
            break
    if not found:
        return None
    return Counter(found).most_common(1)[0][0]


def is_image_ref(text: object) -> bool:
    return isinstance(text, str) and text.strip().lower().endswith(IMAGE_SUFFIXES)


# ---------------------------------------------------------------- drawing (demo data + tests)

def encode_bits(code: str) -> str:
    code = code.strip()
    if len(code) == 12:
        code = "0" + code
    if len(code) == 8:
        s = "101" + "".join(L_CODE[int(c)] for c in code[:4]) + "01010" + "".join(R_CODE[int(c)] for c in code[4:]) + "101"
        return s
    kinds = FIRST[int(code[0])]
    s = "101"
    for k, c in zip(kinds, code[1:7]):
        s += (L_CODE if k == "L" else G_CODE)[int(c)]
    s += "01010" + "".join(R_CODE[int(c)] for c in code[7:]) + "101"
    return s


def render(code: str, module: int = 3, height: int = 90, quiet: int = 10, digits: bool = True) -> Image.Image:
    from PIL import ImageDraw
    bits = encode_bits(code)
    w = (len(bits) + 2 * quiet) * module
    im = Image.new("L", (w, height + (18 if digits else 6)), 255)
    d = ImageDraw.Draw(im)
    for i, b in enumerate(bits):
        if b == "1":
            d.rectangle([(i + quiet) * module, 3, (i + quiet + 1) * module - 1, height], fill=0)
    if digits:
        d.text((quiet * module, height + 4), code, fill=0)
    return im
