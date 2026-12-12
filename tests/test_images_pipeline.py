import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageFilter

import helpers
from gtinforge import bench, catalog, config as cfgmod, images, sim
from gtinforge.pipeline import Pipeline
from gtinforge.store import Store


def img_bytes(im, fmt="JPEG"):
    b = io.BytesIO()
    im.save(b, fmt)
    return b.getvalue()


class ImageTests(unittest.TestCase):
    def test_quality_metrics(self):
        sharp = images.decode(sim.render_pack("ok", ("Novara", "Classic", "Whole Milk", "1 l"), "a"))
        blurry = sharp.filter(ImageFilter.GaussianBlur(9))
        self.assertGreater(images.sharpness(sharp), images.sharpness(blurry) * 3)
        life = images.decode(sim.render_pack("lifestyle", ("Novara", "Classic", "Whole Milk", "1 l"), "a"))
        self.assertGreater(images.analyze(sharp).pack_score, 0.8)
        self.assertLess(images.analyze(life).pack_score, 0.0)

    def test_dhash_consensus_and_difference(self):
        a = images.decode(sim.render_pack("ok", ("Novara", "Classic", "Whole Milk", "1 l"), "a"))
        b = images.decode(sim.render_pack("ok_jitter", ("Novara", "Classic", "Whole Milk", "1 l"), "b"))
        c = images.decode(sim.render_pack("ok", ("Kestrel", "Gold", "Black Tea", "100 g"), "c"))
        ia, ib, ic = images.analyze(a), images.analyze(b), images.analyze(c)
        self.assertTrue(images.similar(ia.dhash, ia.grid, ib.dhash, ib.grid))        # same pack, other crop/recompression
        self.assertFalse(images.similar(ia.dhash, ia.grid, ic.dhash, ic.grid))       # different brand colours

    def test_broken_and_tiny_payloads(self):
        for bad in (b"", b"not an image at all" * 10, b"\xff\xd8\xff" + b"0" * 200):
            with self.assertRaises(images.BrokenImage):
                images.decode(bad)

    def test_webp_export_is_square_sharded_and_multisize(self):
        im = images.decode(sim.render_pack("ok", ("Novara", "Classic", "Whole Milk", "1 l"), "a"))
        root = Path(tempfile.mkdtemp())
        paths = images.export_webp(im, root, "4006381333931", [400, 120], 80)
        self.assertEqual(paths[0], "images/400/638/133/4006381333931_400.webp")
        for rel, side in zip(paths, (400, 120)):
            with Image.open(root / rel) as w:
                self.assertEqual((w.format, w.size), ("WEBP", (side, side)))


class CatalogTests(unittest.TestCase):
    def test_dedupe_invalid_restricted(self):
        d = Path(tempfile.mkdtemp())
        from gtinforge import gtin as gtinmod
        restricted = "200123400001" + str(gtinmod.check_digit("200123400001"))
        (d / "c.csv").write_text(
            "barcode,title,brand,quantity,price,store\n"
            "4006381333931,Boss Original,Stabilo,1 pcs,1.0,a\n"
            "4006381333931,BOSS ORIGINAL YELLOW,Stabilo,1 pcs,1.1,b\n"
            "4006381333932,Bad checksum,,,,c\n"
            f"{restricted},Store internal,,,,d\n", encoding="utf-8")
        cfg = cfgmod.Config()
        cfg.input.path = "c.csv"
        cfg.base_dir = str(d)
        items, stats = catalog.make_items(cfg)
        self.assertEqual((stats["rows"], stats["unique_valid"], stats["duplicates_merged"], stats["invalid"]), (4, 2, 1, 1))
        by = {i["display"]: i for i in items if i["status"] != "invalid"}
        self.assertEqual(by["4006381333931"]["n_rows"], 2)
        self.assertTrue(any(i["status"] == "invalid" and i["reason"] == "bad_checksum" for i in items))
        self.assertTrue(any(i["status"] == "skipped" and i["reason"] == "restricted_code" for i in items))


class PipelineE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg_path = helpers.make_workspace(rows=80, seed=11)
        cls.ws = cls.cfg_path.parent

    def run_pipeline(self, cfg_path, **kw):
        cfg = cfgmod.load(cfg_path)
        p = Pipeline(cfg, quiet=True, **kw.pop("pipe", {}))
        try:
            return p.run(**kw), p
        finally:
            p.close()

    def test_01_full_run_quality_and_outputs(self):
        s, _ = self.run_pipeline(self.cfg_path)
        self.assertFalse(s.interrupted)
        self.assertEqual(s.counts.get("pending", 0), 0)
        self.assertGreater(s.counts["matched"], 35)
        self.assertGreaterEqual(s.http["retries"], 1)                     # injected 429/503 were retried
        cfg = cfgmod.load(self.cfg_path)
        st = Store(cfg.resolve("out"))
        res = bench.evaluate(st, self.ws / "truth.csv")
        self.assertGreaterEqual(res["precision"], 0.93, res["false_accepts"])
        for r in st.q("SELECT image_path FROM items WHERE status='matched'"):
            self.assertTrue((st.out / r["image_path"]).exists())
        from gtinforge.exports import dump_exports
        dump_exports(st, cfg)
        for name in ("results.csv", "matched.jsonl", "unmatched.jsonl", "uncertain.jsonl", "manifest.json"):
            self.assertTrue((st.out / "exports" / name).exists(), name)
        st.close()

    def test_02_wrong_sizes_and_traps_are_never_matched(self):
        cfg = cfgmod.load(self.cfg_path)
        st = Store(cfg.resolve("out"))
        truth = bench.load_truth(self.ws / "truth.csv")
        bad = {"wrong_size", "multipack", "watermark", "lowres", "broken", "gtin_conflict", "lifestyle"}
        wrong = [g for g, t in truth.items() if t["scenario"] in bad and
                 st.get_item(g) is not None and st.get_item(g)["status"] == "matched"]
        self.assertEqual(wrong, [])
        st.close()

    def test_03_rerun_is_free(self):
        cfg = cfgmod.load(self.cfg_path)
        st = Store(cfg.resolve("out"))
        before = st.spent()
        st.close()
        s, _ = self.run_pipeline(self.cfg_path)
        self.assertEqual(s.processed, 0)
        self.assertEqual(s.credits, before)

    def test_04_offline_rescore_uses_only_cache(self):
        s, p = self.run_pipeline(self.cfg_path, retry_statuses=["unmatched", "uncertain", "matched"], pipe={"offline": True})
        self.assertEqual(s.http["requests"], 0)
        self.assertGreater(s.http["cache_hits"], 0)
        self.assertGreater(s.counts["matched"], 35)


class ResumeAndBudget(unittest.TestCase):
    def test_interrupt_and_resume_costs_the_same_as_uninterrupted(self):
        a = helpers.make_workspace(rows=50, seed=21)
        b = helpers.make_workspace(rows=50, seed=21)
        sa, _ = PipelineE2E.run_pipeline(self, a)
        s1, _ = PipelineE2E.run_pipeline(self, b, pipe={"stop_after": 12})
        self.assertTrue(s1.interrupted)
        done_after_first = Store(cfgmod.load(b).resolve("out"))
        self.assertGreater(done_after_first.counts().get("pending", 0), 0)
        done_after_first.close()
        s2, _ = PipelineE2E.run_pipeline(self, b)
        self.assertFalse(s2.interrupted)
        self.assertEqual(s2.counts, sa.counts)
        self.assertEqual(s2.credits, sa.credits)                          # no paid request was repeated

    def test_budget_exhaustion_is_clean_and_resumable(self):
        cfg_path = helpers.make_workspace(rows=50, seed=31, budget__total_credits=25)
        s1, _ = PipelineE2E.run_pipeline(self, cfg_path)
        self.assertTrue(s1.budget_exhausted)
        self.assertLessEqual(s1.credits, 25)
        self.assertGreater(s1.counts.get("pending", 0), 0)
        # raise the cap (cached work is free) and continue
        import yaml
        raw = yaml.safe_load(cfg_path.read_text())
        raw["budget"]["total_credits"] = 0
        cfg_path.write_text(yaml.safe_dump(raw))
        s2, _ = PipelineE2E.run_pipeline(self, cfg_path)
        self.assertEqual(s2.counts.get("pending", 0), 0)

    def test_dry_run_changes_nothing(self):
        cfg_path = helpers.make_workspace(rows=40, seed=41)
        cfg = cfgmod.load(cfg_path)
        p = Pipeline(cfg, quiet=True)
        est = p.estimate()
        self.assertGreater(est["to_process"], 20)
        self.assertGreater(est["max_credits"], est["expected_credits"] > 0 and 0)
        self.assertEqual(p.store.counts(), {})
        p.close()


class BenchTests(unittest.TestCase):
    def test_wilson(self):
        lo, hi = bench.wilson(97, 100)
        self.assertTrue(0.91 < lo < 0.93 and 0.98 < hi < 0.99)
        self.assertEqual(bench.wilson(0, 0), (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
