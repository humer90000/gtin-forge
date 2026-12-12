import json
import os
import tempfile
import unittest
from pathlib import Path

import yaml

import helpers
from gtinforge import config as cfgmod
from gtinforge.config import ConfigError, ProviderCfg
from gtinforge.fetch import Response
from gtinforge.judge import RemoteJudge
from gtinforge.models import Item
from gtinforge.pagecheck import find_gtins
from gtinforge.providers import resolve
from gtinforge.providers.base import ProviderError, build_query
from gtinforge.providers.openfoodfacts import OpenFoodFactsProvider
from gtinforge.providers.searxng import SearxngProvider
from gtinforge.providers.serper import SerperProvider

ITEM = Item("04006381333931", "4006381333931", "Stabilo Boss Original", "Stabilo", "1 pcs")


def cfg_with(**kw):
    c = cfgmod.Config()
    for k, v in kw.items():
        setattr(c, k, v)
    return c


class ProviderTests(unittest.TestCase):
    def test_query_ladder(self):
        self.assertEqual(build_query(ITEM, "barcode"), "4006381333931")
        self.assertEqual(build_query(ITEM, "barcode_brand"), "4006381333931 Stabilo")
        self.assertIn("1 pcs", build_query(ITEM, "title_qty"))

    def test_serper_request_and_parse(self):
        os.environ["TEST_SERPER_KEY"] = "secret-key-123"
        c = cfg_with(providers={"serper": ProviderCfg(api_key_env="TEST_SERPER_KEY", gl="rs", hl="sr")})
        p = SerperProvider(c.provider("serper"), c)
        p.preflight()
        req = p.request(ITEM, "barcode")
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.headers["X-API-KEY"], "secret-key-123")
        body = json.loads(req.body)
        self.assertEqual((body["q"], body["gl"], body["hl"]), ("4006381333931", "rs", "sr"))
        self.assertNotIn("secret-key-123", req.body.decode())       # key never in body / cache key
        self.assertNotIn("secret-key-123", req.url + req.cache_key())
        payload = {"images": [{"title": "Boss", "imageUrl": "https://cdn.shop.com/a.jpg", "imageWidth": 800,
                               "imageHeight": 800, "link": "https://www.shop.com/p/1", "domain": "shop.com", "position": 1},
                              {"title": "no url"}]}
        cands = p.parse(ITEM, "barcode", Response(200, json.dumps(payload).encode()))
        self.assertEqual(len(cands), 1)
        self.assertEqual((cands[0].width, cands[0].domain, cands[0].rank), (800, "shop.com", 1))

    def test_missing_key_fails_fast(self):
        os.environ.pop("NOPE_KEY", None)
        c = cfg_with(providers={"serper": ProviderCfg(api_key_env="NOPE_KEY")})
        with self.assertRaises(ProviderError):
            SerperProvider(c.provider("serper"), c).preflight()

    def test_openfoodfacts_parse(self):
        c = cfg_with()
        p = OpenFoodFactsProvider(ProviderCfg(), c)
        ok = {"status": 1, "product": {"code": "4006381333931", "product_name": "Boss", "brands": "Stabilo",
                                       "quantity": "1 pcs", "image_front_url": "https://images.off/x.jpg"}}
        cands = p.parse(ITEM, "barcode", Response(200, json.dumps(ok).encode()))
        self.assertTrue(cands[0].gtin_record)
        self.assertEqual(cands[0].title, "Stabilo Boss 1 pcs")
        self.assertEqual(p.parse(ITEM, "barcode", Response(200, b'{"status":0}')), [])

    def test_searxng_parse(self):
        c = cfg_with(providers={"searxng": ProviderCfg(base_url="http://localhost:8080")})
        p = SearxngProvider(c.provider("searxng"), c)
        data = {"results": [{"img_src": "https://i.example/a.jpg", "url": "https://www.shop.example/x", "title": "T"},
                            {"img_src": "data:image/png;base64,AAAA", "url": "https://x", "title": "inline"}]}
        out = p.parse(ITEM, "barcode", Response(200, json.dumps(data).encode()))
        self.assertEqual([x.domain for x in out], ["shop.example"])

    def test_resolve(self):
        self.assertIs(resolve("serper"), SerperProvider)
        with self.assertRaises(ProviderError):
            resolve("nope")


class PageCheckTests(unittest.TestCase):
    def test_json_ld_microdata_and_text(self):
        html = '<script type="application/ld+json">{"@type":"Product","name":"X","gtin13":"4006381333931"}</script>'
        g, meta = find_gtins(html)
        self.assertEqual(g, {"04006381333931"})
        self.assertEqual(meta["name"], "X")
        g, _ = find_gtins('<span itemprop="gtin13">4006381333931</span>')
        self.assertEqual(g, {"04006381333931"})
        g, _ = find_gtins("<p>EAN: 4006381333931 | sku 1234567</p>")
        self.assertEqual(g, {"04006381333931"})
        self.assertEqual(find_gtins("<p>order 4006381333932</p>")[0], set())    # bad checksum ignored


class ConfigTests(unittest.TestCase):
    def _write(self, d):
        p = Path(tempfile.mkdtemp()) / "c.yaml"
        p.write_text(yaml.safe_dump(d))
        return p

    def test_unknown_key_is_an_error(self):
        with self.assertRaises(ConfigError) as cm:
            cfgmod.load(self._write({"outputt": {}}))
        self.assertIn("unknown key", str(cm.exception))

    def test_wrong_type_and_ranges(self):
        with self.assertRaises(ConfigError):
            cfgmod.load(self._write({"run": {"workers": "many"}}))
        with self.assertRaises(ConfigError):
            cfgmod.load(self._write({"scoring": {"accept": 0.3, "reject": 0.6}}))

    def test_hardcoded_secret_rejected(self):
        with self.assertRaises(ConfigError):
            cfgmod.load(self._write({"providers": {"serper": {"api_key_env": "sk-live-abcdef"}}}))

    def test_defaults_load(self):
        c = cfgmod.load(self._write({}))
        self.assertEqual(c.cascade[0].provider, "openfoodfacts")


class JudgeTests(unittest.TestCase):
    def test_parse_reply(self):
        v = RemoteJudge.parse_reply('Sure: {"best": 1, "same_product": "yes", "reason": "same flavour"}', 3)
        self.assertEqual((v.answer, v.choice), ("yes", 1))
        self.assertEqual(RemoteJudge.parse_reply('{"best": null, "same_product": "no", "reason": "x"}', 2).answer, "no")
        self.assertEqual(RemoteJudge.parse_reply('{"best": 9, "same_product": "yes"}', 2).answer, "unsure")
        self.assertEqual(RemoteJudge.parse_reply("I think so", 2).answer, "unsure")

    def test_request_shape_never_leaks_key(self):
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), "white").save(buf, "JPEG")
        os.environ["TEST_JUDGE_KEY"] = "judge-secret"
        c = cfg_with()
        c.judge.api_key_env = "TEST_JUDGE_KEY"
        c.judge.endpoint, c.judge.model = "https://judge.example/v1/messages", "m1"
        j = RemoteJudge(c)
        from gtinforge.models import Candidate, Evaluated
        req = j.build_request(ITEM, [(Evaluated(Candidate(url="u")), buf.getvalue())])
        body = json.loads(req.body)
        self.assertEqual(req.headers["x-api-key"], "judge-secret")
        self.assertNotIn("judge-secret", req.body.decode())
        self.assertEqual(body["messages"][0]["content"][0]["type"], "image")
        self.assertIn("JSON only", body["messages"][0]["content"][-1]["text"])


if __name__ == "__main__":
    unittest.main()
