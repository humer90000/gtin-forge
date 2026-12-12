# Changelog

## Unreleased
- Found by the live test on real barcodes: Open Food Facts provider asks for the full-size file; low-res rule checks the longest side (`min_short_px` for the other); exact-barcode records are not vetoed for a busy background; photos of the barcode itself are rejected.
- Barcode pictures: `barcode_image` column / picture paths in the barcode column, built-in EAN-13/UPC-A/EAN-8 reader, `gtinforge scan`, duplicate digits+picture collapsed.

## 0.1.0
- Resumable cascade pipeline (SQLite WAL state, content-addressed HTTP cache, cost ledger).
- Providers: Serper, Open Food Facts, SearXNG, local supplier feed; plugin interface.
- Evidence-based scoring with hard vetoes; lazy OCR; cross-site image consensus; optional capped judge.
- Pack-size engine (500 g vs 1 kg vs 3 x 500 g), language packs, GTIN repair.
- WebP export (square, multi-size, sharded), CSV/JSONL/manifest exports, HTML report, offline review UI.
- `bench` (precision/recall with Wilson CI) and `--calibrate`; offline re-scoring from cache.
- Offline simulated web + synthetic 1000-row demo with injected failure modes.
