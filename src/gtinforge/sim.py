# offline "mini internet" used for the demo, benchmarks and tests
from __future__ import annotations

import colorsys
import csv
import hashlib
import io
import json
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from . import gtin as gtinmod
from .config import Config
from .fetch import Request, Response
from .models import Candidate, Item
from .providers.base import Provider, build_query
from .textnorm import domain_of

SEARCH_URL = "https://sim-search.example/images"

BRANDS = ["Novara", "Brightfield", "Kestrel", "Marlowe", "Sunvale", "Orchard & Co", "Tidewell", "Greywood",
          "Lumenia", "Alpenrose", "Harborlight", "Pinecrest", "Velora", "Ashgrove", "Mirabel", "Oakhaven",
          "Stonemill", "Quillon", "Fernhollow", "Redwater"]
LINES = ["Classic", "Organic", "Gold", "Light", "Family", "Select", "Fresh", "Rustic", "Reserve", "Daily"]
LANGS = [("en", 40), ("de", 15), ("es", 15), ("pl", 15), ("ru", 15)]
# key: (names by language, dimension, unit, sizes)
CATS: Dict[str, Tuple[Dict[str, str], str, List[float]]] = {
    "milk": ({"en": "Whole Milk", "de": "Vollmilch", "es": "Leche Entera", "pl": "Mleko Pelne", "ru": "Молоко цельное"}, "l", [0.5, 1, 1.5, 2]),
    "yogurt": ({"en": "Natural Yogurt", "de": "Naturjoghurt", "es": "Yogur Natural", "pl": "Jogurt Naturalny", "ru": "Йогурт натуральный"}, "g", [150, 200, 400, 500]),
    "coffee": ({"en": "Ground Coffee", "de": "Filterkaffee", "es": "Cafe Molido", "pl": "Kawa Mielona", "ru": "Кофе молотый"}, "g", [250, 500, 1000]),
    "pasta": ({"en": "Spaghetti", "de": "Spaghetti Nudeln", "es": "Espaguetis", "pl": "Makaron Spaghetti", "ru": "Спагетти"}, "g", [400, 500, 1000]),
    "rice": ({"en": "Long Grain Rice", "de": "Langkornreis", "es": "Arroz Largo", "pl": "Ryz Dlugoziarnisty", "ru": "Рис длиннозерный"}, "g", [500, 1000, 2000]),
    "granola": ({"en": "Crunchy Granola", "de": "Knuspermuesli", "es": "Granola Crujiente", "pl": "Granola Chrupiaca", "ru": "Гранола хрустящая"}, "g", [250, 375, 500]),
    "juice": ({"en": "Orange Juice", "de": "Orangensaft", "es": "Zumo de Naranja", "pl": "Sok Pomaranczowy", "ru": "Апельсиновый сок"}, "ml", [200, 330, 1000, 1500]),
    "water": ({"en": "Still Water", "de": "Stilles Wasser", "es": "Agua sin Gas", "pl": "Woda Niegazowana", "ru": "Вода негазированная"}, "l", [0.5, 1.5, 5]),
    "choc": ({"en": "Milk Chocolate", "de": "Vollmilchschokolade", "es": "Chocolate con Leche", "pl": "Czekolada Mleczna", "ru": "Молочный шоколад"}, "g", [90, 100, 200]),
    "cookies": ({"en": "Butter Cookies", "de": "Butterkekse", "es": "Galletas de Mantequilla", "pl": "Herbatniki Maslane", "ru": "Печенье сливочное"}, "g", [150, 200, 400]),
    "oil": ({"en": "Olive Oil", "de": "Olivenoel", "es": "Aceite de Oliva", "pl": "Oliwa z Oliwek", "ru": "Оливковое масло"}, "ml", [250, 500, 750, 1000]),
    "tomato": ({"en": "Chopped Tomatoes", "de": "Gehackte Tomaten", "es": "Tomate Troceado", "pl": "Pomidory Krojone", "ru": "Помидоры резаные"}, "g", [400, 800]),
    "chips": ({"en": "Potato Chips", "de": "Kartoffelchips", "es": "Patatas Fritas", "pl": "Chipsy Ziemniaczane", "ru": "Картофельные чипсы"}, "g", [90, 150, 200]),
    "shampoo": ({"en": "Repair Shampoo", "de": "Repair Shampoo", "es": "Champu Reparador", "pl": "Szampon Regenerujacy", "ru": "Шампунь восстанавливающий"}, "ml", [250, 400, 500]),
    "toothpaste": ({"en": "Whitening Toothpaste", "de": "Zahncreme Weiss", "es": "Pasta Dental Blanqueadora", "pl": "Pasta Wybielajaca", "ru": "Зубная паста отбеливающая"}, "ml", [75, 100, 125]),
    "detergent": ({"en": "Laundry Detergent", "de": "Waschmittel", "es": "Detergente Ropa", "pl": "Proszek do Prania", "ru": "Стиральный порошок"}, "kg", [1, 2, 4]),
    "tea": ({"en": "Black Tea", "de": "Schwarztee", "es": "Te Negro", "pl": "Herbata Czarna", "ru": "Чёрный чай"}, "g", [50, 100, 200]),
    "beer": ({"en": "Pale Lager", "de": "Helles Bier", "es": "Cerveza Rubia", "pl": "Piwo Jasne", "ru": "Светлое пиво"}, "ml", [330, 500]),
    "soda": ({"en": "Cola Soda", "de": "Cola Limonade", "es": "Refresco de Cola", "pl": "Napoj Cola", "ru": "Газировка кола"}, "ml", [330, 500, 1500]),
    "dogfood": ({"en": "Dog Food Beef", "de": "Hundefutter Rind", "es": "Comida Perro Ternera", "pl": "Karma dla Psa Wolowina", "ru": "Корм для собак говядина"}, "kg", [1.5, 3, 10]),
}
PREFIXES = ["400", "401", "402", "590", "840", "841", "460", "50", "30", "80", "87", "90", "73", "64", "57", "38",
            "385", "859", "594", "599", "760", "20" + "0"]  # last one is in-store (restricted) on purpose
SCENARIOS = [("clean", 51), ("no_gtin", 9), ("qty_unknown", 4), ("wrong_size", 7), ("multipack", 4),
             ("watermark", 3), ("lowres", 3), ("broken", 2), ("gtin_conflict", 3), ("nothing", 6),
             ("ambiguous", 3), ("lifestyle", 2), ("wrong_variant", 3)]
CORRECT_SCENARIOS = {"clean", "no_gtin", "qty_unknown", "ambiguous"}
WHITE_DOMAINS = ["freshmart.example", "grocer-online.example", "brandhub.example"]
NEUTRAL_DOMAINS = ["catalogue-hub.example", "shopzone.example", "dailybasket.example", "megastore.example"]
BLACK_DOMAINS = ["stockphotos.example", "imgfarm.example"]
WM_EXTRA = "imgshare.example"


def _fmt_qty(value: float, unit: str, rng: random.Random) -> str:
    v = value
    opts = []
    if unit == "g":
        opts = [f"{v:g} g", f"{v:g}g"] + ([f"{v / 1000:g} kg".replace(".", ","), f"{v / 1000:g} kg"] if v >= 1000 else [])
    elif unit == "kg":
        opts = [f"{v:g} kg", f"{v:g}kg".replace(".", ","), f"{v * 1000:g} g"]
    elif unit == "ml":
        opts = [f"{v:g} ml", f"{v:g}ml"] + ([f"{v / 1000:g} l".replace(".", ","), f"{v / 1000:g} L"] if v >= 1000 else [])
    else:
        opts = [f"{v:g} l", f"{v:g} L".replace(".", ","), f"{v * 1000:g} ml"]
    return rng.choice(opts)


def _canon_qty(value: float, unit: str) -> str:
    return f"{value:g} {unit}"


def _typo(word: str, rng: random.Random) -> str:
    if len(word) < 5:
        return word
    i = rng.randrange(1, len(word) - 2)
    return word[:i] + word[i + 1] + word[i] + word[i + 2:]


def generate(out_dir: str | Path, rows: int = 1000, seed: int = 42) -> Dict[str, Any]:
    # write catalog.csv, world.jsonl (hidden simulator state) and truth.csv (grading key)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    n_products = int(rows / 1.03)
    seen = set()
    world: List[dict] = []
    catalog: List[dict] = []
    weights_sc = [w for _, w in SCENARIOS]
    names_sc = [n for n, _ in SCENARIOS]

    def make_code(prefix: str, length: int) -> str:
        while True:
            body = prefix + "".join(rng.choice("0123456789") for _ in range(length - 1 - len(prefix)))
            code = body + str(gtinmod.check_digit(body))
            if code not in seen:
                seen.add(code)
                return code

    stats = {"rows": 0, "products": 0, "invalid": 0, "restricted": 0, "duplicates": 0, "excel_sci": 0, "zero_stripped": 0}
    for _ in range(n_products):
        cat_key = rng.choice(list(CATS))
        names, unit, sizes = CATS[cat_key]
        brand, line = rng.choice(BRANDS), rng.choice(LINES)
        lang = rng.choices([l for l, _ in LANGS], [w for _, w in LANGS])[0]
        size = rng.choice(sizes)
        sibling = rng.choice([s for s in sizes if s != size] or [size * 2])
        roll = rng.random()
        # barcode flavour
        flavour = "ean13"
        if roll < 0.015:
            flavour = "invalid"
        elif roll < 0.03:
            flavour = "restricted"
        elif roll < 0.032:
            flavour = "excel"
        elif roll < 0.052:
            flavour = "upca"
        if flavour == "restricted":
            code = make_code("200", 13)
        elif flavour == "upca":
            code = make_code("0" + rng.choice(["12", "36", "49", "72", "85"]), 12)
        else:
            code = make_code(rng.choice([p for p in PREFIXES if not p.startswith("20")]), 13)
        shown = code
        if flavour == "invalid":
            shown = code[:-1] + str((int(code[-1]) + rng.randint(1, 9)) % 10)
            stats["invalid"] += 1
        elif flavour == "excel":
            shown = f"{int(code) / 1e12:.5f}E+12".replace("0E", "E")
            stats["excel_sci"] += 1
        elif flavour == "upca" and rng.random() < 0.5:
            shown = code.lstrip("0")
            stats["zero_stripped"] += 1
        elif flavour == "restricted":
            stats["restricted"] += 1
        sc = rng.choices(names_sc, weights_sc)[0]
        reveal = rng.choices([1, 2, 3], [60, 25, 15])[0]
        canon_qty = _canon_qty(size, unit)
        entry = {"code": code, "brand": brand, "line": line, "cat": cat_key, "lang": lang, "name_en": names["en"],
                 "name_lang": names.get(lang, names["en"]), "size": size, "unit": unit, "qty": canon_qty,
                 "sibling_qty": _canon_qty(sibling, unit), "scenario": sc, "reveal": reveal,
                 "mult": rng.choice([2, 3, 4, 6]), "web_lang": lang if rng.random() < 0.85 else "en",
                 "other_line": rng.choice([l for l in LINES if l != line])}
        world.append(entry)
        n_dup = 2 if rng.random() < 0.03 else 1
        for d in range(n_dup):
            name = entry["name_lang"]
            style = rng.choice("AAABBCD")
            qty_col = _fmt_qty(size, unit, rng)
            qty_in_title = style in "AC"
            parts = {"A": [brand, line, name], "B": [name, brand, line], "C": [brand, line, name], "D": [brand, line, name]}[style]
            if style == "D":
                parts = [p if len(p) < 7 else p[:4] + "." for p in parts]
            if rng.random() < 0.06:
                k = rng.randrange(len(parts))
                parts[k] = " ".join(_typo(w, rng) for w in parts[k].split())
            title = " ".join(parts + ([qty_col] if qty_in_title else []))
            if style == "C":
                title = title.upper()
            if rng.random() < 0.08:
                qty_col = ""
                title = " ".join(parts + [_fmt_qty(size, unit, rng)])
            catalog.append({"barcode": shown, "title": title, "brand": brand if rng.random() < 0.85 else "",
                            "quantity": qty_col, "price": f"{rng.uniform(0.6, 18):.2f}",
                            "store": f"store-{rng.randint(1, 41):02d}", "_code": code})
            stats["rows"] += 1
            if d:
                stats["duplicates"] += 1
        stats["products"] += 1
    rng.shuffle(catalog)
    _add_barcode_pictures(catalog, out, random.Random(seed * 7 + 1), stats)
    with (out / "catalog.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["barcode", "barcode_image", "title", "brand", "quantity", "price", "store"])
        w.writeheader()
        w.writerows({k: v for k, v in r.items() if k != "_code"} for r in catalog)
    with (out / "world.jsonl").open("w", encoding="utf-8") as f:
        for e in world:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    sim = SimWorld(world)
    with (out / "truth.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["barcode", "correct_key", "scenario"])
        w.writeheader()
        for i, e in enumerate(world):
            g = gtinmod.parse(e["code"])
            keys = [Candidate(url=s.image_url).key for s in sim.specs(i) if s.correct]
            w.writerow({"barcode": g.display, "correct_key": "|".join(keys), "scenario": e["scenario"]})
    stats["scenarios"] = {n: sum(1 for e in world if e["scenario"] == n) for n in names_sc}
    return stats


def _add_barcode_pictures(catalog: List[dict], out: Path, rng: random.Random, stats: Dict[str, Any]) -> None:
    # ~20% of rows come with a picture only (digits cell empty), ~20% with digits AND a picture,
    # a few rows have a mangled digits cell plus a good picture
    from PIL import Image, ImageFilter
    import numpy as np
    from . import barcode_reader
    folder = out / "barcodes"
    folder.mkdir(exist_ok=True)
    stats.update({"pictures_only": 0, "pictures_and_digits": 0, "pictures_fixing_bad_digits": 0})
    for r in catalog:
        r["barcode_image"] = ""
        code = r["_code"]
        pic_only = rng.random() < 0.2
        both = not pic_only and rng.random() < 0.25
        mangled = r["barcode"] != code and r["barcode"] != code.lstrip("0")
        if not (pic_only or both or (mangled and rng.random() < 0.5)):
            continue
        im = barcode_reader.render(code, module=rng.choice([2, 3, 3, 4]), height=rng.choice([60, 80, 100]),
                                   digits=rng.random() < 0.6)
        roll = rng.random()
        if roll < 0.15:
            im = im.filter(ImageFilter.GaussianBlur(0.6))
        elif roll < 0.3:
            a = np.asarray(im, float) + np.random.RandomState(rng.randrange(10 ** 6)).normal(0, 14, (im.height, im.width))
            im = Image.fromarray(np.clip(a, 0, 255).astype("uint8"))
        elif roll < 0.4:
            bg = Image.new("L", (im.width + 120, im.height + 90), 235)
            bg.paste(im, (60, 45))
            im = bg.rotate(rng.uniform(-1.5, 1.5), fillcolor=235)
        name = f"{rng.getrandbits(32):08x}.{'png' if rng.random() < 0.6 else 'jpg'}"
        im.convert("RGB").save(folder / name, quality=88)
        r["barcode_image"] = f"barcodes/{name}"
        if pic_only:
            r["barcode"] = ""
            stats["pictures_only"] += 1
        elif both:
            stats["pictures_and_digits"] += 1
        else:
            stats["pictures_fixing_bad_digits"] += 1


@dataclass
class Spec:
    slot: int
    role: str
    domain: str
    title: str
    image_kind: str
    page_kind: str
    shows: Tuple[str, str, str, str]       # brand, line, name, qty label rendered on the image
    declared: Tuple[int, int]
    correct: bool
    token: str = ""

    @property
    def image_url(self) -> str:
        return f"https://cdn.{self.domain}/m/{self.token}.jpg"

    @property
    def page_url(self) -> str:
        return f"https://{self.domain}/p/{self.token}"


class SimWorld:
    def __init__(self, entries: List[dict]):
        self.entries = entries
        self.by_code = {gtinmod.parse(e["code"]).value: i for i, e in enumerate(entries)}

    # deterministic candidate list for entry i (independent of the query tier)
    def specs(self, i: int) -> List[Spec]:
        e = self.entries[i]
        rng = random.Random(f"spec:{i}:{e['code']}")
        names = CATS[e["cat"]][0]
        nm = names.get(e["web_lang"], names["en"])
        T = f"{e['brand']} {e['line']} {nm}"
        Q = e["qty"].replace(" l", " l")
        sc = e["scenario"]
        out: List[Spec] = []

        def add(role, domain, title, ik, pk, shows, declared=(900, 900), correct=False):
            s = Spec(len(out), role, domain, title, ik, pk, shows, declared, correct)
            s.token = f"{i:06x}{s.slot:02x}" + hashlib.sha1(f"{i}:{s.slot}:{domain}".encode()).hexdigest()[:6]
            out.append(s)

        shows_ok = (e["brand"], e["line"], e["name_en"], Q)
        wd = rng.choice(WHITE_DOMAINS)
        nd = rng.choice(NEUTRAL_DOMAINS)
        nd2 = rng.choice([d for d in NEUTRAL_DOMAINS if d != nd])
        if sc == "clean":
            add("good", wd, f"{T} {Q}", "ok", "ld_ok", shows_ok, correct=True)
            if rng.random() < 0.65:
                add("dup", nd, f"{e['brand']} {nm} {e['line']} {Q}", "ok_jitter", "plain", shows_ok, correct=True)
        elif sc == "no_gtin":
            add("good", nd, f"{T} {Q}", "ok", "plain", shows_ok, correct=True)
            add("dup", nd2, f"{T} - {Q}", "ok_jitter", "plain", shows_ok, correct=True)
        elif sc == "qty_unknown":
            add("good", nd, f"{T}", "ok", "plain", shows_ok, correct=True)
        elif sc == "wrong_size":
            sq = e["sibling_qty"]
            add("wrong", rng.choice([wd, nd]), f"{T} {sq}", "ok", rng.choice(["plain", "ld_sibling"]),
                (e["brand"], e["line"], e["name_en"], sq))
            add("wrong", nd2, f"{T} {sq}", "ok_jitter", "plain", (e["brand"], e["line"], e["name_en"], sq))
        elif sc == "multipack":
            m = e["mult"]
            add("wrong", nd, rng.choice([f"{T} {m} x {Q}", f"{T} {Q} multipack", f"{T} pack of {m}"]), "ok", "plain",
                (e["brand"], e["line"], e["name_en"], f"{m} x {Q}"))
        elif sc == "watermark":
            dom = rng.choice(BLACK_DOMAINS + [WM_EXTRA])
            add("wrong", dom, f"{T} {Q}", "watermark", "plain", shows_ok)
        elif sc == "lowres":
            add("wrong", wd, f"{T} {Q}", "lowres", "ld_ok", shows_ok, declared=rng.choice([(150, 150), (0, 0)]))
        elif sc == "broken":
            add("wrong", wd, f"{T} {Q}", "broken", "plain", shows_ok)
        elif sc == "gtin_conflict":
            add("wrong", wd, f"{T} {Q}", "ok", "ld_sibling", shows_ok)
        elif sc == "ambiguous":
            add("good", nd, f"{e['brand']} {nm} {Q}", "ok", "plain", shows_ok, correct=True)
        elif sc == "lifestyle":
            add("wrong", nd, f"{T} {Q}", "lifestyle", "plain", shows_ok)
        elif sc == "wrong_variant":
            add("wrong", nd, f"{e['brand']} {e['other_line']} {nm} {Q}", "ok", "plain",
                (e["brand"], e["other_line"], e["name_en"], Q))
        # unrelated noise (other products), present in every scenario
        n_noise = 6 if sc == "nothing" else rng.randint(2, 4)
        for _ in range(n_noise):
            j = rng.randrange(len(self.entries))
            if j == i:
                j = (j + 1) % len(self.entries)
            o = self.entries[j]
            on = CATS[o["cat"]][0].get(o["web_lang"], CATS[o["cat"]][0]["en"])
            add("noise", rng.choice(NEUTRAL_DOMAINS + WHITE_DOMAINS), f"{o['brand']} {o['line']} {on} {o['qty']}", "ok",
                "plain", (o["brand"], o["line"], o["name_en"], o["qty"]))
        # stable shuffle of ranks (good results are not always first)
        order = list(range(len(out)))
        rng.shuffle(order)
        return [out[k] for k in order]

    def page_html(self, spec: Spec, i: int) -> str:
        e = self.entries[i]
        if spec.page_kind in ("ld_ok", "ld_sibling"):
            code = e["code"]
            if spec.page_kind == "ld_sibling":
                body = e["code"][:-1]
                body = body[:-1] + str((int(body[-1]) + 3) % 10)
                code = body + str(gtinmod.check_digit(body))
            ld = {"@context": "https://schema.org", "@type": "Product", "name": spec.title,
                  "gtin13": code.zfill(13) if len(code) <= 13 else code, "image": spec.image_url,
                  "brand": {"@type": "Brand", "name": e["brand"]}}
            return ("<html><head><title>%s</title><script type=\"application/ld+json\">%s</script></head>"
                    "<body><h1>%s</h1><p>In stock</p></body></html>" % (spec.title, json.dumps(ld), spec.title))
        return f"<html><head><title>{spec.title}</title></head><body><h1>{spec.title}</h1><p>Great product. Free delivery.</p></body></html>"


# image rendering
_FONT_PATHS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
               "C:/Windows/Fonts/arialbd.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]


def _font(size: int):
    for p in _FONT_PATHS:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap(draw, text, font, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=font) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    return lines + ([cur] if cur else [])


def render_pack(kind: str, shows: Tuple[str, str, str, str], seed: str) -> bytes:
    brand, line, name, label = shows
    rng = random.Random(seed)
    hue = int(hashlib.md5(brand.encode()).hexdigest()[:4], 16) / 65535.0
    base = tuple(int(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.55, 0.78))
    dark = tuple(int(c * 0.65) for c in base)
    S = 800
    im = Image.new("RGB", (S, S), (255, 255, 255))
    if kind == "lifestyle":
        px = im.load()
        warm = (rng.randint(150, 220), rng.randint(110, 170), rng.randint(70, 130))
        for y in range(S):
            for x in range(0, S, 1):
                px[x, y] = (warm[0] - y // 12, warm[1] - x // 16, warm[2] + (x + y) // 20)
        d0 = ImageDraw.Draw(im)
        for _ in range(40):
            x, y, r = rng.randint(0, S), rng.randint(0, S), rng.randint(20, 90)
            d0.ellipse((x - r, y - r, x + r, y + r), outline=(255, 255, 255), width=3)
    scale = 0.5 if kind == "lifestyle" else (0.93 if kind == "ok_jitter" else 1.0)
    pack = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pack)
    pd.rounded_rectangle((200, 70, 600, 730), radius=46, fill=base + (255,), outline=dark + (255,), width=6)
    pd.rounded_rectangle((200, 70, 600, 190), radius=46, fill=dark + (255,))
    pd.rectangle((200, 130, 600, 190), fill=dark + (255,))
    f_brand = _font(46)
    bl = _wrap(pd, brand.upper(), f_brand, 360)
    for k, t in enumerate(bl[:2]):
        pd.text((400 - pd.textlength(t, font=f_brand) / 2, 90 + k * 50), t, font=f_brand, fill=(255, 255, 255, 255))
    f_line = _font(34)
    pd.text((400 - pd.textlength(line, font=f_line) / 2, 215), line, font=f_line, fill=(255, 255, 255, 235))
    f_name = _font(42)
    y = 300
    for t in _wrap(pd, name, f_name, 340)[:3]:
        pd.text((400 - pd.textlength(t, font=f_name) / 2, y), t, font=f_name, fill=(255, 255, 255, 255))
        y += 54
    pd.rounded_rectangle((240, 560, 560, 690), radius=26, fill=(255, 255, 255, 255))
    f_lab = _font(66 if len(label) <= 9 else 50)
    pd.text((400 - pd.textlength(label, font=f_lab) / 2, 585), label, font=f_lab, fill=(0, 0, 0, 255))
    if scale != 1.0:
        side = int(S * scale)
        pack = pack.resize((side, side), Image.LANCZOS)
        ox = (S - side) // 2 + (rng.randint(-14, 14) if kind == "ok_jitter" else (S // 4 if kind == "lifestyle" else 0))
        oy = (S - side) // 2 + (rng.randint(-14, 14) if kind == "ok_jitter" else (S // 5 if kind == "lifestyle" else 0))
        im.paste(pack, (ox, oy), pack)
    else:
        im.paste(pack, (0, 0), pack)
    if kind == "watermark":
        ov = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        f = _font(92)
        od.rectangle((0, 300, 800, 470), fill=(255, 255, 255, 215))      # translucent banner, like stock sites do
        od.text((400 - od.textlength("STOCKPHOTO", font=f) / 2, 335), "STOCKPHOTO", font=f, fill=(20, 20, 20, 235))
        im = Image.alpha_composite(im.convert("RGBA"), ov).convert("RGB")
    if kind == "lowres":
        im = im.resize((150, 150), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=70 if kind == "ok_jitter" else 88)
    return buf.getvalue()


# transport
class SimulatedTransport:
    # drop-in replacement for UrllibTransport serving the simulated web

    def __init__(self, world: SimWorld, fail_rate: float = 0.03, latency_ms: float = 0.0, seed: int = 1):
        self.world, self.fail_rate, self.latency = world, fail_rate, latency_ms / 1000.0
        self.seed = seed
        self._seen: Dict[str, int] = {}
        self._lock = threading.Lock()
        self.counts: Dict[str, int] = {"search": 0, "page": 0, "image": 0, "failed": 0}
        self._img_cache: Dict[str, bytes] = {}

    @classmethod
    def from_config(cls, cfg: Config) -> "SimulatedTransport":
        o = cfg.provider("simulated").options
        path = cfg.resolve(str(o.get("world", "world.jsonl")))
        entries = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
        return cls(SimWorld(entries), float(o.get("fail_rate", 0.03)), float(o.get("latency_ms", 0.0)),
                   int(o.get("seed", 1)))

    def _flaky(self, req: Request) -> Optional[Response]:
        key = req.cache_key()
        with self._lock:
            n = self._seen.get(key, 0)
            self._seen[key] = n + 1
        h = int(hashlib.md5(f"{self.seed}:{key}".encode()).hexdigest()[:6], 16) / 0xFFFFFF
        if n == 0 and h < self.fail_rate:
            with self._lock:
                self.counts["failed"] += 1
            return Response(429, b"slow down", {"retry-after": "0"}) if h < self.fail_rate / 2 else Response(503, b"")
        return None

    def request(self, req: Request, timeout: float | None = None, max_bytes: int = 0) -> Response:
        if self.latency:
            time.sleep(self.latency)
        failed = self._flaky(req)
        if failed:
            return failed
        url = req.url
        if url == SEARCH_URL:
            return self._search(req)
        host = domain_of(url)
        if url.endswith("/robots.txt"):
            return Response(404, b"")
        path = url.split(host, 1)[-1]
        if path.startswith("/m/") or path.startswith("/p/"):
            token = path.rsplit("/", 1)[-1].replace(".jpg", "")
            try:
                i, slot = int(token[:6], 16), int(token[6:8], 16)
                spec = self.world.specs(i)[next(k for k, s in enumerate(self.world.specs(i)) if s.slot == slot)]
            except (ValueError, StopIteration, IndexError):
                return Response(404, b"")
            if spec.token != token:
                return Response(404, b"")
            if path.startswith("/p/"):
                with self._lock:
                    self.counts["page"] += 1
                return Response(200, self.world.page_html(spec, i).encode(), {"content-type": "text/html"})
            with self._lock:
                self.counts["image"] += 1
            if spec.image_kind == "broken":
                return Response(200, random.Random(token).randbytes(900), {"content-type": "image/jpeg"})
            return Response(200, render_pack(spec.image_kind, spec.shows, token), {"content-type": "image/jpeg"})
        return Response(404, b"")

    def _search(self, req: Request) -> Response:
        meta = json.loads((req.body or b"{}").decode()).get("_sim", {})
        gtin = meta.get("gtin", "")
        tier = {"barcode": 1, "barcode_brand": 2, "title_qty": 3}.get(meta.get("tier", "barcode"), 1)
        i = self.world.by_code.get(gtin)
        with self._lock:
            self.counts["search"] += 1
        if i is None:
            return Response(200, json.dumps({"images": []}).encode(), {"content-type": "application/json"})
        e = self.world.entries[i]
        specs = self.world.specs(i)
        if tier < e["reveal"]:
            specs = [s for s in specs if s.role == "noise"][:3]
        out = []
        for pos, s in enumerate(specs, start=1):
            w, h = s.declared
            out.append({"title": s.title, "imageUrl": s.image_url, "imageWidth": w, "imageHeight": h,
                        "link": s.page_url, "domain": s.domain, "position": pos})
        return Response(200, json.dumps({"images": out}).encode(), {"content-type": "application/json"})


class SimulatedProvider(Provider):
    # serper-shaped provider for the simulated web (the item key rides inside the request body)
    name = "simulated"

    def request(self, item: Item, tier: str) -> Optional[Request]:
        q = build_query(item, tier)
        if not q:
            return None
        body = json.dumps({"q": q, "num": self.cfg.num, "_sim": {"gtin": item.gtin, "tier": tier}},
                          sort_keys=True).encode()
        return Request(SEARCH_URL, "POST", {"Content-Type": "application/json"}, body)

    def parse(self, item, tier, resp):
        from .providers.serper import SerperProvider
        return SerperProvider.parse(self, item, tier, resp)   # same response shape as Serper
