# gtin-forge

Give it a list of barcodes. It gives you one clean, verified product image per barcode, plus a log that tells you
why each image was accepted or rejected.

I built it for the boring and expensive part of product catalogue work: you have hundreds of thousands of EAN/UPC
codes, you need a picture of the right pack for each one, and every search API call costs money. Most scripts for this
job fail in the same three ways. They burn credits on duplicates and retries, they happily accept a 1 kg bag for a
500 g product, and they die halfway through with nothing saved. gtin-forge is built around those three problems.

![live run on 100 real barcodes](docs/screenshots/real-3-processing.png)

## What it does

* Reads a catalogue (CSV, TSV, JSONL, XLSX). The barcode can be digits, a **picture of the barcode**, or both. If a row
  has both and they agree, the duplicate is dropped. If the digits are broken (Excel turned them into `4.0E+12`, a
  digit is wrong) and a readable picture exists, the picture wins.
* Repairs and validates codes (check digit, lost leading zeros, `.0` suffixes), merges duplicate rows, and skips
  in-store codes that no web source can know.
* Looks for images cheapest source first and stops at the first confident answer: your own supplier feed, then Open
  Food Facts, then a paid search API (Serper) or a self-hosted SearXNG.
* Judges every candidate on evidence, not on search rank: is the barcode on the page, does the title and brand match,
  does the pack size match (500 g is not 1 kg is not 3 x 500 g), is it a real product photo, is it big and sharp
  enough, is there a watermark, do two unrelated sites show the same picture.
* Sends only the doubtful cases to an optional second opinion (a vision model behind an HTTP API, hard-capped to a
  small share of all items), and from there to a keyboard-driven review page for a human.
* Exports square, white-background WebP files in several sizes, sharded into folders so a million files stay
  manageable, plus CSV/JSONL results, a manifest and an HTML report.
* Stops and resumes at any point. Every network response is cached, every paid call is booked in a ledger, and a
  re-run after a crash repeats no paid request.

## Tested on real barcodes

I ran it on 200 real products from [Open Food Facts](https://world.openfoodfacts.org) (two batches of 100, 12
countries) over the real network. Details and the list of bugs the test found are in
[examples/real-test](examples/real-test/README.md).

| | batch 1 | batch 2 |
|---|---|---|
| barcodes read correctly (digits, picture or repaired) | 100 / 100 | 100 / 100 |
| image found, checked and exported as WebP | 97 | 94 |
| not matched | 3 (low resolution) | 3 no image in the source, 1 low resolution, 1 photo of the barcode |
| invalid in the source data (bad check digit) | 0 | 1 |

| barcodes in | statistics | processing |
|---|---|---|
| ![barcodes](docs/screenshots/real-1-barcodes.png) | ![statistics](docs/screenshots/real-2-statistics.png) | ![processing](docs/screenshots/real-3-processing.png) |

Some honest notes about that test:

* "Matched" means the picture belongs to the Open Food Facts record that carries exactly this barcode. I looked at
  every exported image and found no wrong product, but that is a check by eye, not a labelled ground truth.
* The first run of batch 1 matched **1 of 100**. Thumbnails were too small for my low-resolution rule and real
  user photos failed my "clean pack shot" rule. I fixed the rules, so batch 1 is development data, and the barcode
  photo check came from batch 2. Neither batch is a clean hold-out.
* Open Food Facts images are uploaded by users. Some are shelf shots or hands holding a pack. If you need studio pack
  shots you need a second source behind it.
* Only the free exact-lookup step was run live. The search providers and the second-opinion judge are implemented and
  unit-tested against recorded responses, but I have not run them against the live APIs.
* The barcode pictures in this test were drawn from the real codes. I had no source of photographed barcodes.

## How it works

```
catalogue (digits and/or barcode pictures)
  -> pick one code per row, validate, repair, dedupe, skip in-store codes
  -> state.sqlite (WAL): items, candidates, http cache, cost ledger
  -> per item, cheapest source first:   local feed -> Open Food Facts -> Serper / SearXNG
         every request: cache -> budget -> per-host rate limit -> adaptive concurrency -> retry -> circuit breaker
  -> per candidate: text evidence, page GTIN proof, image checks, cross-site consensus, lazy OCR
  -> score + hard vetoes  ->  matched | gray zone | unmatched
  -> gray zone: optional judge (capped), then human review page
  -> WebP export, results, report
```

**Wrong pack sizes.** A quantity parser understands `500g`, `0,5 kg`, `3x500 g`, `pack of 6` and friends (language packs
for German and Polish are included, you can add your own). If the expected size is a single pack and the listing says
multipack, the candidate is vetoed no matter how good the rest looks. When the text does not mention a size, a local OCR
pass reads the weight printed on the pack. A page that states a *different* valid barcode (flavour or size siblings)
is vetoed too.

**Credit usage.** Each unique code is searched once. Exact-lookup sources are free and go first. Paid tiers go
`barcode` -> `barcode + brand` -> `title + size` and a tier whose query would be identical to an earlier one is skipped.
`--dry-run` forecasts the cost before you spend anything, a short `--limit` pilot gives a measured forecast, and a hard
budget stops the run cleanly.

**Resilience.** Token bucket per host, AIMD concurrency (backs off on 429/503, grows back on success), exponential
backoff with full jitter that honours `Retry-After`, a circuit breaker per host, size limits on every download, SSRF
guard (no private addresses, redirects re-checked) and `robots.txt` respect for third-party pages.

More detail in [docs/architecture.md](docs/architecture.md). Writing your own source or judge: [docs/plugins.md](docs/plugins.md).

## Install

Requirements: Python 3.10 or newer. Runtime dependencies are Pillow, NumPy and PyYAML. Optional: `pytesseract` plus the
`tesseract` binary for the pack-size and watermark OCR, `openpyxl` for `.xlsx` input.

```bash
git clone https://github.com/humer90000/gtin-forge.git
cd gtin-forge
python3 -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[ocr,xlsx]"                               # drop extras you do not need
```

OCR is optional and the pipeline degrades gracefully without it. To enable it, install Tesseract:

```bash
sudo apt-get install tesseract-ocr          # Debian / Ubuntu
brew install tesseract                      # macOS
choco install tesseract                     # Windows (or the UB Mannheim installer), make sure it is on PATH
```

Check the install: `gtinforge --version`, then `python -m unittest discover -s tests` (58 tests, about a minute).

## Configure

Everything is one YAML file. Start from [config/pipeline.example.yaml](config/pipeline.example.yaml).

```yaml
input:
  path: catalog.csv
  columns: {barcode: ean, barcode_image: ean_picture, title: name, brand: brand, quantity: size}
  # image_dir: pictures            # where barcode pictures live, default: next to the input file
  # on_conflict: text              # digits and picture decode to different codes: text | picture

output: {dir: out, image_sizes: [1000, 400, 120], webp_quality: 82}

run: {workers: 12, ocr: auto, skip_restricted: true, respect_robots: true}

budget:
  total_credits: 6000                # hard stop, 0 = unlimited
  per_provider: {serper: 5000, judge: 600}

cascade:                             # cheapest first, the first confident candidate ends the search
  - provider: localfeed
  - provider: openfoodfacts
  - provider: serper
    tiers: [barcode, barcode_brand, title_qty]

providers:
  localfeed:
    options: {path: supplier_feed.csv, barcode_col: ean, url_col: image_url, title_col: name, page_col: product_url}
  openfoodfacts: {cost_per_call: 0, rate_per_sec: 2}
  serper: {api_key_env: SERPER_API_KEY, gl: us, hl: en, num: 10, cost_per_call: 1, rate_per_sec: 20}

scoring: {accept: 0.90, reject: 0.40, min_side_px: 400, min_short_px: 100}
domains: {file: domains.yaml}        # your whitelist / blacklist, see config/domains.example.yaml
judge: {kind: none}                  # none | remote
language: {packs: [default, de, pl]}
```

Notes:

* **Secrets only come from environment variables.** A config that contains a literal key is rejected. Set
  `SERPER_API_KEY` (and `JUDGE_API_KEY` if you use the judge) in the shell, in your service manager or in a `.env` file
  you load yourself. [.env.example](.env.example) lists the names.
  PowerShell: `$env:SERPER_API_KEY = "..."`.
* **Be polite to free services.** Open Food Facts is a volunteer project. Keep `rate_per_sec` low and put a real
  contact in `run.user_agent`.
* **Barcode pictures** can live in their own column (`barcode_image`) or you can put the path straight into the
  `barcode` column. Supported: EAN-13, UPC-A, EAN-8, upside down, vertical, blurred or inside a larger photo. Only
  codes with a valid check digit are accepted. Check a picture with `gtinforge scan path/to/picture.png`.
* **Second opinion (optional).** `judge.kind: remote` posts the shortlisted images to an HTTP endpoint that speaks a
  messages-style JSON API. Set `judge.endpoint`, `judge.model`, optional `judge.headers`, and `max_judge_share`
  (default 5 percent of all items). With `kind: none` the doubtful cases go straight to the review page.
* **Scoring** weights are plain config and can be re-fitted from your own labelled sample with `gtinforge bench --calibrate`.

## Run

```bash
gtinforge run my.yaml --dry-run          # volume and credit forecast, no network, no state change
gtinforge run my.yaml --limit 200        # pilot run, gives a measured forecast for the rest
gtinforge run my.yaml                    # the real thing. Ctrl-C is safe, run it again to resume
gtinforge status my.yaml                 # counts per status
gtinforge report my.yaml                 # out/report.html
gtinforge review my.yaml                 # out/review.html for the gray zone, press E to export decisions.json
gtinforge apply-review my.yaml decisions.json
gtinforge export my.yaml --format shopify
gtinforge run my.yaml --offline --retry matched,unmatched,uncertain   # re-score from cache, zero requests
```

Useful flags: `--workers N`, `--retry STATUS[,STATUS]` to re-process items in those statuses, `--quiet`, `-v`.

Exit codes: `0` finished, `2` config or input error, `3` budget exhausted (raise it and run again, it resumes),
`130` interrupted (progress is saved).

Output layout:

```
out/
  images/ABC/DEF/GHI/<barcode>_{1000,400,120}.webp
  exports/results.csv, results.jsonl, matched.jsonl, uncertain.jsonl, unmatched.jsonl, manifest.json
  logs/run-<timestamp>.jsonl          one line per decision, with the evidence behind it
  report.html, review.html            created by the report and review commands
  state.sqlite, cache/                the state and the HTTP cache, they belong to you, copy or archive them freely
```

Resume and recovery: items are committed one by one. Items that were in flight during a crash are claimed again after
their lease expires. Because every response is cached, even those cost nothing to redo. Changing the scoring rules
and re-running with `--offline --retry ...` re-judges everything from the cache for free.

Measuring accuracy on your own data: label a sample (`barcode,correct_key,scenario`), then
`gtinforge bench my.yaml --truth labels.csv` prints precision with a Wilson 95 percent interval, recall and a
per-scenario table.

## Try it without any API keys

The repo ships a synthetic 1000-row catalogue and a simulated web with injected traps (wrong sizes, multipacks,
watermarks, broken files, look-alike variants, 429/503 errors, barcode pictures):

```bash
cd examples/demo-1000
gtinforge run config.yaml --dry-run
gtinforge run config.yaml
gtinforge report config.yaml --truth truth.csv
gtinforge bench  config.yaml --truth truth.csv
```

Results on that synthetic data (it only tells you the plumbing and the traps work, it says little about real-world
precision; the scoring was tuned on seed 42, seed 777 is the fairer number):

| run | items | matched | precision | recall | judge calls |
|---|---|---|---|---|---|
| seed 42, rules + simulated judge | 946 | 631 | 99.7 % | 98.4 % | 39 |
| seed 777, rules + simulated judge | 477 | 300 | 99.3 % | 96.4 % | 23 |
| seed 42, rules only (re-scored offline) | 946 | 604 | 100 % | 94.5 % | 0 |

The simulated judge is a noisy stand-in, not a model. Screenshots of the demo: [bench](docs/screenshots/terminal-bench.png),
[resume](docs/screenshots/terminal-resume.png), [review page](docs/screenshots/review-ui.png), [reading barcode pictures](docs/screenshots/terminal-pictures.png).

## Limitations

* Search-based sources and the judge have not been exercised against live APIs (see the test notes above).
* The cross-site image consensus uses perceptual hashes and cannot separate look-alike packs of the same brand.
* Barcode reading is a small built-in decoder for the common retail symbologies. It handles clean and moderately
  degraded pictures; heavily skewed phone photos will need a dedicated library.
* Images belong to whoever made them. The tool finds and standardises pictures, you are responsible for licences,
  site terms and API terms for the ones you keep. Open Food Facts data is ODbL, its images are CC BY-SA.

## Development

```bash
pip install -e ".[dev]"
make test        # python -m unittest discover -s tests
make lint        # ruff
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md). MIT licensed.
