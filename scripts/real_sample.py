#!/usr/bin/env python3
"""Build a small catalogue of REAL barcodes from Open Food Facts for a live test.

    python scripts/real_sample.py --out /tmp/real --rows 100 --seed 1

Writes catalog.csv, barcodes/*.png (barcode pictures drawn from the real codes) and config.yaml.
Product data comes from Open Food Facts (ODbL), please keep the attribution if you publish it.
"""
import argparse
import collections
import csv
import json
import random
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from gtinforge import barcode_reader  # noqa: E402

UA = {"User-Agent": "gtin-forge-test/0.1 (portfolio test)"}
COUNTRIES = ["en:france", "en:germany", "en:spain", "en:poland", "en:united-states", "en:italy",
             "en:united-kingdom", "en:ukraine", "en:czech-republic", "en:netherlands", "en:belgium", "en:bulgaria"]

CONFIG = """input:
  path: catalog.csv
output: {dir: out, image_sizes: [1000, 400, 120]}
run: {workers: 4, ocr: auto, respect_robots: false, user_agent: "gtin-forge-test/0.1 (portfolio test)"}
budget: {total_credits: 0}
cascade:
  - provider: openfoodfacts
providers:
  openfoodfacts: {cost_per_call: 0, rate_per_sec: 2}
judge: {kind: none}
language: {packs: [default, de, pl]}
"""


def search(params):
    url = "https://world.openfoodfacts.org/api/v2/search?" + urllib.parse.urlencode(params)
    for _ in range(3):
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40))
        except Exception:
            time.sleep(2)
    return {"products": []}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--rows", type=int, default=100)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--skip", help="json file with codes to leave out (an earlier batch)")
    a = ap.parse_args()
    out = Path(a.out)
    (out / "barcodes").mkdir(parents=True, exist_ok=True)
    skip = set(json.load(open(a.skip))) if a.skip else set()
    pool = {}
    for c in COUNTRIES:
        for page in (1, 2):
            d = search({"fields": "code,product_name,brands,quantity,countries_tags", "page_size": 40, "page": page,
                        "sort_by": "unique_scans_n", "countries_tags": c})
            for p in d.get("products", []):
                code = p.get("code", "")
                if code.isdigit() and len(code) in (8, 12, 13) and p.get("product_name") and p.get("brands") and code not in skip:
                    pool.setdefault(code, p)
        time.sleep(1)
    rng = random.Random(a.seed)
    by = collections.defaultdict(list)
    for p in pool.values():
        by[(p.get("countries_tags") or ["?"])[0]].append(p)
    chosen = []
    for v in by.values():
        rng.shuffle(v)
        chosen += v[:12]
    rng.shuffle(chosen)
    chosen = chosen[:a.rows]
    # 55% digits only, 25% digits + picture, 15% picture only, 5% damaged digits + picture
    modes = (["digits"] * 55 + ["both"] * 25 + ["picture"] * 15 + ["damaged"] * 5)[:len(chosen)]
    rng.shuffle(modes)
    with (out / "catalog.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["barcode", "barcode_image", "title", "brand", "quantity", "price", "store"])
        for p, mode in zip(chosen, modes):
            code, digits, pic = p["code"], p["code"], ""
            if mode != "digits":
                im = barcode_reader.render(code, module=rng.choice([2, 3, 3, 4]), height=rng.choice([60, 80, 100]),
                                           digits=rng.random() < 0.6)
                pic = f"barcodes/{code}.png"
                im.convert("RGB").save(out / pic)
            if mode == "picture":
                digits = ""
            elif mode == "damaged":
                digits = code[:-1] + str((int(code[-1]) + 3) % 10)
            w.writerow([digits, pic, p["product_name"], p["brands"].split(",")[0], p.get("quantity") or "", "", "real-test"])
    (out / "config.yaml").write_text(CONFIG, encoding="utf-8")
    json.dump([p["code"] for p in chosen], open(out / "codes.json", "w"))
    print(f"{len(chosen)} real barcodes -> {out}")


if __name__ == "__main__":
    main()
