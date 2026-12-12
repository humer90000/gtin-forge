# Live test on 200 real barcodes

Two batches of 100 real products (12 countries, EAN-13/EAN-8) taken from Open Food Facts, processed with the real
pipeline over the real network (`openfoodfacts` provider, 2 requests/s, no simulator, no paid credits).
`scripts/real_sample.py` builds such a batch; the catalogue columns are real product names, brands and quantities.

The barcode input is mixed on purpose: 55 % digits only, 25 % digits + picture, 15 % picture only, 5 % damaged digits
+ a good picture. The pictures are drawn from the real codes (there is no source of photographed barcodes here).

| | batch 1 | batch 2 |
|---|---|---|
| rows | 100 | 100 |
| codes resolved correctly (digits / picture / repaired) | 100 / 100 | 100 / 100 |
| matched, image exported as WebP | 97 | 94 |
| no image in the source record | 0 | 3 |
| low resolution original | 3 | 1 |
| photo of the barcode instead of the product (rejected) | 0 | 1 |
| invalid code in the source (check digit does not match) | 0 | 1 |
| wall time of the live run | ~6 min | ~2.6 min |

How to read this
* "matched" means: the picture belongs to the record that carries exactly this barcode. I looked at every exported
  image on contact sheets and found no wrong product, but the check is by eye, not a labelled ground truth.
* Open Food Facts pictures are user uploads: some are shelf or hand photos. They are accepted as long as the record is
  keyed by the barcode; a catalogue that needs clean pack shots needs a second source behind this one.
* The first run of batch 1 matched 1 of 100 (thumbnails were too small for the low-res rule and real photos failed the
  pack-shot rule). Fixes found that way: the provider now asks for the full-size file, the size rule uses the longest
  side, a picture from an exact-barcode record is no longer vetoed for a busy background, and photos of the barcode
  itself are rejected. Batch 1 was therefore used for tuning, and the fix for barcode photos came from batch 2, so
  neither batch is a clean hold-out any more. Re-scoring after each change was free (`--offline --retry`, from cache).
* This only exercises the free exact-lookup step. Search-based steps (Serper, SearXNG) and the judge were not run live.

Product data: Open Food Facts contributors, ODbL. The exported images are not included here; check their licence
(CC BY-SA) before you reuse them.
