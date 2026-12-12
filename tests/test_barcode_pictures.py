import csv
import random
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
import yaml
from PIL import Image, ImageFilter

from gtinforge import barcode_reader as br, catalog, config as cfgmod, gtin


def rand_code(rng, n=13):
    body = "".join(rng.choice("0123456789") for _ in range(n - 1))
    return body + str(gtin.check_digit(body))


class ReaderTests(unittest.TestCase):
    def test_roundtrip_ean13_upca_ean8(self):
        rng = random.Random(4)
        for n in (13, 13, 13, 12, 8):
            c = rand_code(rng, n)
            got = br.decode(br.render(c))
            self.assertEqual(got, c if n != 12 else "0" + c)

    def test_upside_down_vertical_and_embedded(self):
        c = rand_code(random.Random(9))
        im = br.render(c, module=3)
        self.assertEqual(br.decode(im.rotate(180, expand=True, fillcolor=255)), c)
        self.assertEqual(br.decode(im.rotate(90, expand=True, fillcolor=255)), c)
        bg = Image.new("L", (im.width + 300, im.height + 200), 225)
        bg.paste(im, (140, 90))
        self.assertEqual(br.decode(bg), c)

    def test_blur_ok_and_garbage_is_none(self):
        c = rand_code(random.Random(2))
        self.assertEqual(br.decode(br.render(c, module=3).filter(ImageFilter.GaussianBlur(1.0))), c)
        self.assertIsNone(br.decode(Image.new("L", (300, 100), 128)))
        self.assertIsNone(br.decode(b"not an image"))

    def test_wrong_checksum_never_returned(self):
        c = rand_code(random.Random(3))
        bad = c[:-1] + str((int(c[-1]) + 1) % 10)
        self.assertIsNone(br.decode(br.render(bad)))


class CatalogPictureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gf-pic-"))
        rng = random.Random(1)
        self.codes = [rand_code(rng) for _ in range(6)]
        (self.tmp / "pics").mkdir()
        for i, c in enumerate(self.codes):
            br.render(c).convert("RGB").save(self.tmp / "pics" / f"{i}.png")
        other = rand_code(rng)
        br.render(other).convert("RGB").save(self.tmp / "pics" / "other.png")
        self.other = other
        Image.new("RGB", (200, 80), "white").save(self.tmp / "pics" / "blank.png")
        rows = [
            ("0", self.codes[0], "pics/0.png"),            # same code twice -> one
            ("1", self.codes[1], ""),                      # digits only
            ("2", "", "pics/2.png"),                       # picture only
            ("3", self.codes[3], "pics/other.png"),        # conflict
            ("4", self.codes[4][:-1] + "0" if self.codes[4][-1] != "0" else self.codes[4][:-1] + "1", "pics/4.png"),  # bad digits, good picture
            ("5", self.codes[5], "pics/blank.png"),        # unreadable picture, good digits
            ("6", "", "pics/blank.png"),                   # nothing usable
            ("7", self.codes[1], "pics/1.png"),            # duplicate of row 1
        ]
        with (self.tmp / "catalog.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "barcode", "barcode_image", "title"])
            for i, b, p in rows:
                w.writerow([i, b, p, f"item {i}"])

    def make(self, **inp):
        d = {"input": {"path": "catalog.csv", **inp}, "output": {"dir": "out"}, "cascade": [{"provider": "localfeed"}]}
        p = self.tmp / "c.yaml"
        p.write_text(yaml.safe_dump(d), encoding="utf-8")
        return cfgmod.load(p)

    def test_one_code_per_row_and_stats(self):
        items, st = catalog.make_items(self.make())
        keys = {i["gtin"] for i in items if i["status"] != "invalid"}
        want = {gtin.parse(self.codes[k]).value for k in (0, 1, 2, 3, 4, 5)}
        self.assertEqual(keys, want)
        self.assertEqual(st["rows"], 8)
        self.assertEqual(st["text_and_picture_same"], 2)
        self.assertEqual(st["text_picture_conflict"], 1)
        self.assertEqual(st["from_picture"], 2)      # row 2 and row 4
        self.assertEqual(st["picture_unreadable"], 2)
        self.assertEqual(st["invalid"], 1)           # row 6
        self.assertEqual(st["duplicates_merged"], 1)

    def test_conflict_policy(self):
        items, _ = catalog.make_items(self.make(on_conflict="picture"))
        keys = {i["gtin"] for i in items}
        self.assertIn(gtin.parse(self.other).value, keys)
        self.assertNotIn(gtin.parse(self.codes[3]).value, keys)

    def test_picture_path_inside_barcode_column(self):
        p = self.tmp / "only.csv"
        p.write_text("barcode,title\npics/2.png,x\n", encoding="utf-8")
        d = {"input": {"path": "only.csv"}, "output": {"dir": "out"}, "cascade": [{"provider": "localfeed"}]}
        (self.tmp / "o.yaml").write_text(yaml.safe_dump(d), encoding="utf-8")
        items, st = catalog.make_items(cfgmod.load(self.tmp / "o.yaml"))
        self.assertEqual(items[0]["gtin"], gtin.parse(self.codes[2]).value)
        self.assertEqual(st["from_picture"], 1)


if __name__ == "__main__":
    unittest.main()
