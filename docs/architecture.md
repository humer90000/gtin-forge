# Architecture

```
catalog (csv/jsonl/xlsx), barcode as digits and/or picture
   |  read pictures, pick one code per row, validate, repair, dedupe, skip in-store codes   catalog.py / gtin.py / barcode_reader.py
   v
state.sqlite (WAL)  <------------------------------------------- store.py  (items, candidates, http_cache, ledger)
   |
   |  per item, cheapest source first, stop at first confident     pipeline.py
   v
cascade: localfeed -> openfoodfacts -> serper (barcode -> barcode+brand -> title+qty)
   |                      every call: cache -> budget -> host rate limit -> AIMD -> retry/backoff -> breaker   fetch.py
   v
candidates ──> A. text evidence (free)   title / brand / pack size / domain / GTIN in text        scoring.py
          └─> B. product page            JSON-LD / microdata / labelled text GTIN                 pagecheck.py
          └─> C. image                   decode, sharpness, packshot-ness, dHash, resolution      images.py
          └─> D. cross-site consensus    visually identical image on 2+ independent domains
          └─> E. OCR (lazy)              pack size printed on the pack, watermark words           ocr.py
   |
   v
logistic score + hard vetoes  ->  matched (>= accept) | gray zone | unmatched (< reject)
                                          |
                                          v
                         judge (optional, capped share)  ->  matched / unmatched / uncertain
                                          |
                                          v
                  uncertain  ->  review.html (keyboard UI) -> decisions.json -> apply-review
   v
export: square white-background WebP (sharded paths), results.csv/jsonl, matched/uncertain/unmatched logs, manifest, report.html
```

## Why the cascade is ordered the way it is

| step | cost | what it contributes |
|------|------|---------------------|
| validate + dedupe | free | each barcode is searched once; checksum failures and in-store codes never cost a credit |
| local feed / Open Food Facts | free | exact GTIN records, often the final answer for packaged food |
| search tier `barcode` | 1 credit | most hits; exact digits in the query are the strongest signal |
| tier `barcode_brand`, `title_qty` | 1 credit each | only for items the previous tier could not confirm; skipped if the query would be identical |

The paid APIs therefore only ever see what cheaper steps could not resolve, and the first confident candidate ends the cascade.

## Decision model

Every candidate gets numeric features; `p = sigmoid(bias + sum(w_i * f_i))`. Weights are plain config
(`scoring.weights`) and can be refit from labels with `gtinforge bench --calibrate`.

Hard vetoes cannot be out-voted by any amount of positive evidence:

* `qty_mismatch`, `multipack` - listing text disagrees with the expected pack size (500 g vs 1 kg, 3 x 500 g, "pack of 6")
* `gtin_conflict` - the product page states a *different* valid GTIN (typical for flavour/size siblings)
* `blacklisted_domain`, `watermark` (OCR words, fuzzy), `low_res`, `broken_image`, `fetch_blocked`, `not_packshot` (busy lifestyle photo)
* `barcode_photo` - the picture is a photo of the barcode itself

Exception: for records that were looked up by exact GTIN (Open Food Facts, your own feed) a text mismatch and a busy background are penalties, not vetoes. The record is keyed by the barcode, the photo may simply be a shelf shot.

## Resilience

* **Checkpoint**: each item is committed when finished; items in flight at a crash are re-claimed after their lease. Every network response is cached, so even the interrupted item costs nothing to redo.
* **Budget**: reservation before a call, booking only after a 2xx response. Failed/retried calls are free. Per-provider and total caps; hitting a cap stops the run cleanly (exit code 3).
* **Backpressure**: token bucket per host, AIMD concurrency (x0.7 on 429/503, +1 after 5 successes), circuit breaker per host, exponential backoff with full jitter, `Retry-After` honoured.
* **Safety**: http(s) only, literal private IPs and DNS-resolved private addresses blocked (SSRF), redirects re-validated, size limits on every download, `robots.txt` respected for third-party pages and images.

## Extending

See [plugins.md](plugins.md).
