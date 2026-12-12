# Contributing

```bash
pip install -e ".[dev]"
make test        # 50+ tests, ~1 min (the end-to-end tests run the pipeline against the simulated web)
make lint
```

Guidelines
- **No secrets in code, config, logs or cache keys.** Providers read keys through `self.api_key()` (environment only). Tests assert this.
- A new decision signal needs (1) a feature in `scoring.py`, (2) a weight in `DEFAULT_WEIGHTS`, (3) a trap in `sim.py` that it
  should catch and a test proving it. Check `gtinforge bench` on a *different seed* than the one you tuned on.
- Keep the pipeline resumable: anything expensive must go through `Fetcher` (cache + budget), never straight to `urllib`.
- Python 3.10+, standard library first; optional dependencies must degrade gracefully (see `ocr.py`).
