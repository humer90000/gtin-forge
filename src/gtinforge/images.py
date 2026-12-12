# image decoding, cheap quality metrics (no ML), perceptual hashing and WebP export
from __future__ import annotations

import io
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 60_000_000


class BrokenImage(ValueError):
    pass


@dataclass
class ImageInfo:
    width: int
    height: int
    sharpness: float        # variance of the Laplacian (higher = sharper)
    white_border: float     # share of near-white pixels in the outer frame (packshot indicator)
    aspect: float
    dhash: int
    mean_rgb: Tuple[int, int, int]
    grid: Tuple[int, ...] = ()      # 4x4 mean-colour grid (48 ints): separates differently coloured packs

    @property
    def min_side(self) -> int:
        return min(self.width, self.height)

    @property
    def pack_score(self) -> float:
        # -1 (busy lifestyle photo) .. +1 (clean product on plain light background)
        s = 2.0 * self.white_border - 1.0
        if self.aspect > 2.2 or self.aspect < 0.45:
            s -= 0.5
        return max(-1.0, min(1.0, s))


def decode(data: bytes) -> Image.Image:
    if not data or len(data) < 64:
        raise BrokenImage("empty or truncated payload")
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:
        raise BrokenImage(str(e)) from e
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def _gray_tiny(im: Image.Image, max_side: int = 512) -> np.ndarray:
    g = im.convert("L")
    if max(g.size) > max_side:
        g.thumbnail((max_side, max_side), Image.BILINEAR)
    return np.asarray(g, dtype=np.float32)


def sharpness(im: Image.Image) -> float:
    g = _gray_tiny(im)
    if min(g.shape) < 3:
        return 0.0
    lap = -4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:]
    return float(lap.var())


def white_edge(im: Image.Image, frac: float = 0.07, thresh: int = 232) -> float:
    g = _gray_tiny(im, 256)
    h, w = g.shape
    bh, bw = max(1, int(h * frac)), max(1, int(w * frac))
    mask = np.zeros_like(g, dtype=bool)
    mask[:bh, :] = mask[-bh:, :] = True
    mask[:, :bw] = mask[:, -bw:] = True
    return float((g[mask] >= thresh).mean())


def dhash(im: Image.Image, size: int = 8) -> int:
    g = im.convert("L").resize((size + 1, size), Image.BILINEAR)
    a = np.asarray(g, dtype=np.int16)
    bits = (a[:, 1:] > a[:, :-1]).flatten()
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return v


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def color_grid(im: Image.Image) -> Tuple[int, ...]:
    return tuple(int(v) for v in np.asarray(im.resize((4, 4), Image.BOX), dtype=np.float32).reshape(-1))


def similar(h1: int, g1: Sequence[int], h2: int, g2: Sequence[int], max_hamming: int = 6, max_color: float = 14.0) -> bool:
    # cheap "same picture on two sites" test: structure (dHash) AND colour layout must agree
    if hamming(h1, h2) > max_hamming:
        return False
    if g1 and g2:
        return float(np.abs(np.asarray(g1, dtype=np.float32) - np.asarray(g2, dtype=np.float32)).mean()) <= max_color
    return True


def analyze(im: Image.Image) -> ImageInfo:
    arr = np.asarray(im.resize((16, 16)), dtype=np.float32).reshape(-1, 3).mean(axis=0)
    w, h = im.size
    return ImageInfo(w, h, sharpness(im), white_edge(im), w / h, dhash(im),
                     (int(arr[0]), int(arr[1]), int(arr[2])), color_grid(im))


def autocrop(im: Image.Image, tol: int = 14, pad: int = 6) -> Image.Image:
    # trim a uniform border (studio background) while keeping a small margin
    bg = Image.new("RGB", im.size, im.getpixel((0, 0)))
    from PIL import ImageChops
    diff = ImageChops.difference(im, bg).convert("L").point(lambda v: 255 if v > tol else 0)
    box = diff.getbbox()
    if not box:
        return im
    l, t, r, b = box
    l, t = max(0, l - pad), max(0, t - pad)
    r, b = min(im.width, r + pad), min(im.height, b + pad)
    if (r - l) < im.width * 0.2 or (b - t) < im.height * 0.2:
        return im
    return im.crop((l, t, r, b))


def to_square(im: Image.Image, size: int, margin: float = 0.04, bg=(255, 255, 255)) -> Image.Image:
    inner = int(size * (1 - 2 * margin))
    im = im.copy()
    im.thumbnail((inner, inner), Image.LANCZOS)
    canvas = Image.new("RGB", (size, size), bg)
    canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
    return canvas


def shard_path(display: str, size: int, ext: str = "webp") -> str:
    d = display.zfill(8)
    return f"images/{d[:3]}/{d[3:6]}/{d[6:9]}/{display}_{size}.{ext}"


def export_webp(im: Image.Image, root: Path, display: str, sizes: Sequence[int], quality: int = 82) -> List[str]:
    # write square white-background WebP renditions; returns relative paths (largest first)
    base = to_square(autocrop(im), max(sizes))
    paths: List[str] = []
    for s in sorted(sizes, reverse=True):
        rel = shard_path(display, s)
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".tmp")
        (base if s == max(sizes) else base.resize((s, s), Image.LANCZOS)).save(
            tmp, format="WEBP", quality=quality, method=4)
        os.replace(tmp, dst)
        paths.append(rel)
    return paths


def thumb_bytes(data: bytes, px: int = 160, fmt: str = "WEBP", quality: int = 70) -> bytes:
    im = decode(data)
    im.thumbnail((px, px), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format=fmt, quality=quality)
    return buf.getvalue()


def as_jpeg(im: Image.Image, max_side: int = 512, quality: int = 80) -> bytes:
    im = im.copy()
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()
