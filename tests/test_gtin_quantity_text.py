import unittest

import helpers
from gtinforge import gtin, langpack, quantity, textnorm


class GtinTests(unittest.TestCase):
    def test_valid_ean13_upca_ean8(self):
        g = gtin.parse("4006381333931")
        self.assertTrue(g.ok and g.kind == "EAN-13" and g.country == "DE")
        self.assertTrue(gtin.parse("036000291452").ok)           # UPC-A
        self.assertEqual(gtin.parse("036000291452").value, "00036000291452")
        self.assertTrue(gtin.parse("96385074").ok)               # EAN-8

    def test_bad_checksum_and_garbage(self):
        self.assertEqual(gtin.parse("4006381333932").reason, "bad_checksum")
        self.assertEqual(gtin.parse("abc").reason, "non_numeric")
        self.assertEqual(gtin.parse("").reason, "empty")
        self.assertEqual(gtin.parse("123456789012345").reason, "too_long")

    def test_spreadsheet_damage(self):
        self.assertEqual(gtin.parse("4.00638E+12").reason, "excel_scientific")
        self.assertEqual(gtin.parse("4006381333931.0").value, "04006381333931")
        g = gtin.parse("36000291452")                              # UPC-A that lost its leading zero
        self.assertTrue(g.ok and g.reason == "zero_padded" and g.display == "036000291452")
        self.assertEqual(gtin.parse(" 4006-3813 33931 ").value, "04006381333931")

    def test_restricted_in_store_codes(self):
        body = "200123400001"
        code = body + str(gtin.check_digit(body))
        self.assertTrue(gtin.parse(code).restricted)
        self.assertFalse(gtin.parse("4006381333931").restricted)


class QuantityTests(unittest.TestCase):
    def test_extract_formats(self):
        q = quantity.extract("Milk 0,5 L fresh")[0]
        self.assertEqual((q.dim, q.total), ("volume", 500.0))
        self.assertEqual(quantity.extract("Pasta 500g")[0].total, 500.0)
        self.assertEqual(quantity.extract("Cola 6 x 330 ml")[0].total, 1980.0)
        self.assertEqual(quantity.extract("Cola 330ml x 6")[0].mult, 6)
        self.assertEqual(quantity.extract("Rice 1.000 g")[0].total, 1000.0)
        self.assertEqual(quantity.extract("Кофе 250 г")[0].total, 250.0)
        self.assertEqual(quantity.extract("Juice 12 fl oz")[0].dim, "volume")
        self.assertEqual(quantity.extract("Sauce 3.2% fat 250ml")[0].total, 250.0)   # % is not a quantity

    def test_no_false_units(self):
        self.assertEqual(quantity.extract("5 grain mix"), [])
        self.assertEqual(quantity.extract("size 10 cm"), [])

    def test_compare_matrix(self):
        exp = quantity.parse_expected("500 g")
        self.assertEqual(quantity.compare(exp, "Brand Pasta 500 g")[0], "match")
        self.assertEqual(quantity.compare(exp, "Brand Pasta 0,5 kg")[0], "match")
        self.assertEqual(quantity.compare(exp, "Brand Pasta 1 kg")[0], "mismatch")
        self.assertEqual(quantity.compare(exp, "Brand Pasta 3 x 500 g")[0], "multipack")
        self.assertEqual(quantity.compare(exp, "Brand Pasta 500 g multipack")[0], "multipack")
        self.assertEqual(quantity.compare(exp, "Brand Pasta pack of 6")[0], "multipack")
        self.assertEqual(quantity.compare(exp, "Brand Pasta")[0], "unknown")
        self.assertEqual(quantity.compare(None, "anything 500 g")[0], "unknown")

    def test_expected_multipack_is_respected(self):
        exp = quantity.parse_expected("6 x 330 ml")
        self.assertEqual(quantity.compare(exp, "Cola 6 x 330 ml")[0], "match")
        self.assertEqual(quantity.compare(exp, "Cola 330 ml")[0], "mismatch")

    def test_language_pack_words(self):
        lang = langpack.load(["default", "de"])
        self.assertTrue(quantity.multipack_hit("Cola Sechserpack 330 ml", lang))
        self.assertFalse(quantity.multipack_hit("Cola Sechserpack 330 ml", langpack.load(["default"])))


class TextTests(unittest.TestCase):
    def test_fold_cyrillic_and_diacritics(self):
        self.assertEqual(textnorm.fold("Молоко цельное"), "moloko celnoe")
        self.assertEqual(textnorm.fold("Čokolada Šumadija Đurđevak"), "cokolada sumadija djurdjevak")

    def test_similarity(self):
        a = "Novara Classic Whole Milk 1 l"
        self.assertGreater(textnorm.title_similarity(a, "Novara Classic Whole Milk 1 l"), 0.95)
        self.assertGreater(textnorm.title_similarity(a, "NOVARA classic Whole Milk"), 0.9)
        self.assertLess(textnorm.title_similarity(a, "Greywood Dog Food Beef 3 kg"), 0.2)

    def test_abbreviation_and_variant_swap(self):
        self.assertGreater(textnorm.title_similarity("Redw. Select Oliv.", "Redwater Select Olive Oil"), 0.8)
        missing, extra = textnorm.token_diff("Marlowe Gold Granola", "Marlowe Organic Granola")
        self.assertEqual((missing, extra), (["gold"], ["organic"]))

    def test_brand_hit(self):
        self.assertTrue(textnorm.brand_hit("Orchard & Co", "orchard co fresh juice"))
        self.assertFalse(textnorm.brand_hit("Novara", "Greywood milk"))
        self.assertIsNone(textnorm.brand_hit("", "anything"))


if __name__ == "__main__":
    unittest.main()
