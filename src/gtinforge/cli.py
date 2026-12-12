# command line interface: ``gtinforge <command>``
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import __version__
from .budget import BudgetExceeded
from .catalog import CatalogError
from .config import ConfigError, load
from .providers.base import ProviderError


def _cfg(args):
    cfg = load(args.config)
    if getattr(args, "workers", None):
        cfg.run.workers = args.workers
    return cfg


def cmd_run(args) -> int:
    from .pipeline import Pipeline
    cfg = _cfg(args)
    pipe = Pipeline(cfg, offline=args.offline, stop_after=args.stop_after, quiet=args.quiet)
    try:
        if args.dry_run:
            est = pipe.estimate()
            print(json.dumps(est, indent=2, ensure_ascii=False))
            return 0
        retry = [s for s in (args.retry or "").split(",") if s]
        s = pipe.run(retry_statuses=retry, limit=args.limit)
        print("\nSummary:", json.dumps({"processed": s.processed, "counts": s.counts, "seconds": s.seconds,
                                         "credits": s.credits, "judge_calls": s.judge_calls, "http": s.http}, ensure_ascii=False))
        from .exports import dump_exports
        dump_exports(pipe.store, cfg)
        if s.budget_exhausted:
            print("Budget exhausted - raise budget.* in the config and run again to resume where it stopped.")
            return 3
        if s.interrupted:
            print("Interrupted - progress is saved, run the same command again to resume.")
            return 130
        return 0
    finally:
        pipe.close()


def cmd_status(args) -> int:
    from .store import Store
    cfg = load(args.config)
    st = Store(cfg.resolve(cfg.output.dir))
    counts = st.counts()
    total = sum(counts.values())
    print(f"items: {total}")
    for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {k:<10} {v:>8}  {100 * v / max(total, 1):5.1f}%")
    print(f"credits spent: {st.spent():.1f}   cache: {st.cache_stats()}")
    st.close()
    return 0


def cmd_report(args) -> int:
    from .report import build_report
    from .store import Store
    cfg = load(args.config)
    st = Store(cfg.resolve(cfg.output.dir))
    from .exports import dump_exports
    dump_exports(st, cfg)
    p = build_report(st, cfg, truth=args.truth)
    print(f"report: {p}")
    st.close()
    return 0


def cmd_bench(args) -> int:
    from . import bench
    from .store import Store
    cfg = load(args.config)
    st = Store(cfg.resolve(cfg.output.dir))
    res = bench.evaluate(st, cfg.resolve(args.truth))
    print(bench.fmt_result(res))
    if args.calibrate:
        w = bench.calibrate(st, cfg, cfg.resolve(args.truth))
        print("\nFitted weights (paste under scoring.weights / scoring.bias):")
        print(json.dumps(w, indent=2))
    (st.out / "bench.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    st.close()
    return 0


def cmd_review(args) -> int:
    from .review import build_review
    from .store import Store
    cfg = load(args.config)
    st = Store(cfg.resolve(cfg.output.dir))
    p = build_review(st, cfg, limit=args.limit)
    print(f"review page: {p}\nOpen it in a browser, decide with the keyboard, press E to export decisions.json,\n"
          f"then: gtinforge apply-review {args.config} decisions.json")
    st.close()
    return 0


def cmd_apply_review(args) -> int:
    from .review import apply_decisions
    from .store import Store
    cfg = load(args.config)
    st = Store(cfg.resolve(cfg.output.dir))
    n = apply_decisions(st, cfg, Path(args.decisions))
    print(f"applied {n} manual decisions")
    st.close()
    return 0


def cmd_sample(args) -> int:
    from .sim import generate
    stats = generate(args.out, rows=args.rows, seed=args.seed)
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    return 0


def cmd_scan(args) -> int:
    from . import barcode_reader
    bad = 0
    for f in args.files:
        code = barcode_reader.decode(f)
        bad += code is None
        print(f"{f}\t{code or '-'}")
    return 1 if bad else 0


def cmd_export(args) -> int:
    from .exports import dump_exports, write_shopify
    from .store import Store
    cfg = load(args.config)
    st = Store(cfg.resolve(cfg.output.dir))
    dump_exports(st, cfg)
    if args.format == "shopify":
        print(write_shopify(st, cfg))
    st.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gtinforge", description="Barcode -> verified product image pipeline")
    p.add_argument("--version", action="version", version=f"gtin-forge {__version__}")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="process the catalogue (resumable)")
    r.add_argument("config")
    r.add_argument("--dry-run", action="store_true", help="estimate volume and credits, no network, no state change")
    r.add_argument("--limit", type=int, help="process at most N items in this run (pilot runs)")
    r.add_argument("--workers", type=int)
    r.add_argument("--retry", help="re-process items in these statuses, e.g. unmatched,uncertain,failed")
    r.add_argument("--offline", action="store_true", help="never touch the network: re-score from cache only")
    r.add_argument("--stop-after", type=int, help="simulate an interruption after N items (demo/testing)")
    r.add_argument("--quiet", action="store_true")
    r.set_defaults(fn=cmd_run)

    s = sub.add_parser("status", help="counts per status")
    s.add_argument("config")
    s.set_defaults(fn=cmd_status)

    rp = sub.add_parser("report", help="build exports and the HTML report")
    rp.add_argument("config")
    rp.add_argument("--truth", help="truth.csv (barcode,correct_key) to include accuracy numbers")
    rp.set_defaults(fn=cmd_report)

    b = sub.add_parser("bench", help="precision/recall against a labelled truth file")
    b.add_argument("config")
    b.add_argument("--truth", required=True)
    b.add_argument("--calibrate", action="store_true", help="fit scoring weights from the truth labels")
    b.set_defaults(fn=cmd_bench)

    rv = sub.add_parser("review", help="build the offline manual-review page for uncertain items")
    rv.add_argument("config")
    rv.add_argument("--limit", type=int, default=200)
    rv.set_defaults(fn=cmd_review)

    ar = sub.add_parser("apply-review", help="import decisions.json exported from the review page")
    ar.add_argument("config")
    ar.add_argument("decisions")
    ar.set_defaults(fn=cmd_apply_review)

    sm = sub.add_parser("sample", help="generate a synthetic demo catalogue + simulated web")
    sm.add_argument("--out", required=True)
    sm.add_argument("--rows", type=int, default=1000)
    sm.add_argument("--seed", type=int, default=42)
    sm.set_defaults(fn=cmd_sample)

    sc = sub.add_parser("scan", help="read the code from barcode pictures")
    sc.add_argument("files", nargs="+")
    sc.set_defaults(fn=cmd_scan)

    ex = sub.add_parser("export", help="(re)write result files")
    ex.add_argument("config")
    ex.add_argument("--format", choices=["csv", "shopify"], default="csv")
    ex.set_defaults(fn=cmd_export)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        return args.fn(args)
    except (ConfigError, CatalogError, ProviderError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except BudgetExceeded as e:
        print(f"error: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
