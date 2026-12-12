# orchestrator: dedupe -> cascade search -> evaluate -> decide -> export, with checkpoint/resume
from __future__ import annotations

import concurrent.futures as cf
import json
import logging
import math
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from . import __version__, catalog, images
from .budget import Budget, BudgetExceeded
from .config import Config
from .fetch import CacheMiss, Fetcher, RobotsGuard, TransportError, UrllibTransport
from .judge import Judge, make_judge
from .models import Evaluated, Item
from .providers import resolve
from .providers.base import Provider, ProviderError, build_query
from .resilience import AIMDLimiter, HostLimiter
from .scoring import Evaluator, ItemRes
from .store import Store

log = logging.getLogger("gtinforge")


@dataclass
class RunSummary:
    processed: int = 0
    counts: Dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0
    interrupted: bool = False
    budget_exhausted: bool = False
    credits: float = 0.0
    judge_calls: int = 0
    http: Dict[str, float] = field(default_factory=dict)
    input_stats: Dict[str, int] = field(default_factory=dict)


class Pipeline:
    def __init__(self, cfg: Config, *, offline: bool = False, transport=None, progress: bool = True,
                 stop_after: Optional[int] = None, quiet: bool = False):
        self.cfg = cfg
        self.out = cfg.resolve(cfg.output.dir)
        self.store = Store(self.out)
        self.offline, self.progress, self.stop_after, self.quiet = offline, progress, stop_after, quiet
        self.stop_event = threading.Event()
        self.budget = Budget(self.store, cfg.budget.total_credits, cfg.budget.per_provider)
        self.limiter = AIMDLimiter(cfg.run.workers, cfg.run.min_workers, max(cfg.run.workers, 2) * 2)
        self.transport = transport or self._default_transport()
        self.fetcher = Fetcher(
            self.transport, self.store, self.budget, limiter=self.limiter,
            host_limiter=HostLimiter(cfg.run.host_rate_per_sec,
                                     {pc_host: pc.rate_per_sec for pc_host, pc in self._rates().items()}),
            max_attempts=cfg.run.max_attempts, base_delay=cfg.run.retry_base_delay,
            max_delay=cfg.run.retry_max_delay, user_agent=cfg.run.user_agent, timeout=cfg.run.http_timeout,
            offline=offline, stop_event=self.stop_event)
        self.robots = RobotsGuard(self.fetcher, cfg.run.user_agent,
                                  enabled=cfg.run.respect_robots and cfg.run.transport == "real")
        self.evaluator = Evaluator(cfg, self.fetcher, self.robots)
        self.providers: Dict[str, Provider] = {}
        for step in cfg.cascade:
            if step.provider not in self.providers:
                self.providers[step.provider] = resolve(step.provider)(cfg.provider(step.provider), cfg)
        self.judge: Judge = make_judge(cfg)
        self._lock = threading.Lock()
        self._done = 0
        self._n_judge = 0
        self._last_shown = -1
        self._judge_cap = 0
        self._tick = {"matched": 0, "uncertain": 0, "unmatched": 0, "failed": 0}
        self._t0 = time.time()
        self._budget_hit = False
        self._log_f = None

    def _rates(self):
        from urllib.parse import urlsplit
        rates = {}
        known = {"serper": "google.serper.dev", "openfoodfacts": "world.openfoodfacts.org"}
        for name, pc in self.cfg.providers.items():
            host = urlsplit(pc.base_url).hostname if pc.base_url else known.get(name)
            if host:
                rates[host] = pc
        return rates

    def _default_transport(self):
        if self.cfg.run.transport == "simulated":
            from .sim import SimulatedTransport
            return SimulatedTransport.from_config(self.cfg)
        return UrllibTransport(self.cfg.run.http_timeout, allow_private=self.cfg.run.allow_private)

    def preflight(self) -> None:
        if self.offline:
            return
        for p in self.providers.values():
            p.preflight()
        self.judge.preflight()

    # input
    def load_input(self) -> Dict[str, int]:
        rows, stats = catalog.make_items(self.cfg)
        added = self.store.save_items(rows)
        stats["new_items"] = added
        stats["already_known"] = len(rows) - added
        self.store.set_meta("input_stats", stats)
        self.store.set_meta("config", self.cfg.as_dict())
        return stats

    def _item(self, row) -> Item:
        extra = json.loads(row["extra_json"] or "{}")
        return Item(row["gtin"], row["display"], row["title"] or "", row["brand"] or "", row["qty_text"] or "",
                    extra, row["n_rows"] or 1, row["weight"] or 1.0)

    # dry run
    def estimate(self) -> Dict[str, object]:
        # cost / volume forecast *without* touching the network or the state database
        rows, stats = catalog.make_items(self.cfg)
        todo = []
        for r in rows:
            if r["status"] != "pending":
                continue
            ex = self.store.get_item(r["gtin"])
            if ex is not None and ex["status"] in ("matched", "unmatched", "uncertain", "skipped", "invalid"):
                continue
            todo.append(r)
        reach = [1.0, 0.6, 0.45]      # conservative share of items that need tier 1 / 2 / 3 (until a pilot gives real numbers)
        providers = {}
        for step in self.cfg.cascade:
            p = self.providers[step.provider]
            exp_calls = max_calls = cached = 0.0
            for ti, tier in enumerate(step.tiers):
                if p.supports(tier):
                    exp_calls += len(todo) * reach[min(ti, 2)]
                    max_calls += len(todo)
            if todo and step.tiers and p.supports(step.tiers[0]):
                sample = todo[:2000]
                for r in sample:
                    it = Item(r["gtin"], r["display"], r["title"], r["brand"], r["qty_text"])
                    try:
                        req = p.request(it, step.tiers[0])
                    except Exception:
                        req = None
                    if req is not None and self.store.cache_get(req.cache_key()) is not None:
                        cached += 1
                cached = cached * len(todo) / len(sample)
            providers[step.provider] = {
                "cost_per_call": p.cost, "tiers": step.tiers,
                "expected_calls": round(max(0.0, exp_calls - cached)), "max_calls": int(max_calls),
                "cached_first_tier": int(cached),
                "expected_credits": round(max(0.0, exp_calls - cached) * p.cost, 2),
                "max_credits": round(max_calls * p.cost, 2)}
        expected = round(sum(v["expected_credits"] for v in providers.values()), 2)
        basis = "default reach model (run a --limit pilot for a measured forecast)"
        finished = sum(v for k, v in self.store.counts().items() if k in ("matched", "unmatched", "uncertain"))
        if finished >= 50 and self.store.spent() > 0:
            per_item = self.store.spent() / finished
            expected = round(per_item * len(todo), 2)
            basis = f"measured from {finished} already processed items ({per_item:.2f} credits/item)"
        return {"input": stats, "to_process": len(todo), "providers": providers,
                "expected_credits": expected, "forecast_basis": basis,
                "max_credits": round(sum(v["max_credits"] for v in providers.values()), 2),
                "budget_total": self.cfg.budget.total_credits or "unlimited"}

    # -- per-item work -----------------------------------------------------------------------------
    def _img_bytes(self, ev: Evaluated, ctx: ItemRes, item: Item) -> Optional[bytes]:
        data = ctx.image_bytes.get(ev.cand.url)
        if data:
            return data
        from .fetch import Request
        try:
            return self.fetcher.fetch(Request(ev.cand.url), provider="web", kind="image", gtin=item.gtin,
                                      max_bytes=self.cfg.run.max_image_bytes).body
        except Exception:
            return None

    def _judge_slot(self) -> bool:
        if self.judge.kind == "none":
            return False
        with self._lock:
            if self._n_judge >= self._judge_cap:
                return False
            self._n_judge += 1
            return True

    def _export(self, item: Item, ev: Evaluated, ctx: ItemRes) -> str:
        data = self._img_bytes(ev, ctx, item)
        if not data:
            raise TransportError("image bytes unavailable for export")
        im = images.decode(data)
        paths = images.export_webp(im, self.out, item.display, self.cfg.output.image_sizes, self.cfg.output.webp_quality)
        return paths[0]

    def process(self, gtin: str) -> str:
        row = self.store.get_item(gtin)
        item = self._item(row)
        self.store.claim(gtin)
        t0 = time.time()
        ctx = ItemRes()
        status, best, reason = "unmatched", None, "no_candidates"
        queries: List[str] = []
        try:
            done = False
            seen = set()
            for step in self.cfg.cascade:
                prov = self.providers[step.provider]
                for tier in step.tiers:
                    if self.stop_event.is_set():
                        raise InterruptedError
                    if not prov.supports(tier):
                        continue
                    q = build_query(item, tier)
                    if not q or (prov.name, q) in seen:
                        continue
                    seen.add((prov.name, q))
                    queries.append(f"{prov.name}:{tier}")
                    cands = prov.search(item, tier, self.fetcher)
                    evs = self.evaluator.evaluate(item, cands, ctx)
                    status, best, reason = self.evaluator.decide(evs)
                    if status == "matched":
                        done = True
                        break
                if done:
                    break
            evs = list(ctx.evs.values())
            decided_by = "rules"
            final = status
            if status == "gray":
                shortlist = [(e, self._img_bytes(e, ctx, item)) for e in
                             sorted((e for e in evs if not e.vetoed and e.image_ok and e.score >= self.cfg.scoring.reject),
                                    key=lambda e: -e.score)[:3]]
                shortlist = [(e, b) for e, b in shortlist if b]
                if shortlist and self._judge_slot():
                    v = self.judge.judge(item, shortlist, self.fetcher)
                    if v.answer == "yes" and v.choice is not None:
                        best, final, decided_by, reason = shortlist[v.choice][0], "matched", "judge", "judge_ok"
                    elif v.answer == "no":
                        final, reason = "unmatched", "judge_no"
                        decided_by = "judge"
                    else:
                        final, reason = "uncertain", "judge_unsure"
                        decided_by = "judge"
                else:
                    final = "uncertain"
                    reason = "gray_zone" if not shortlist or self.judge.kind == "none" else "judge_cap_hit"
            elif status == "unmatched" and best is not None and reason == "low_confidence":
                final = "unmatched"
            image_path = ""
            if final == "matched" and best is not None:
                image_path = self._export(item, best, ctx)
            for e in evs:
                self.store.save_candidate(item.gtin, {
                    "provider": e.cand.provider, "tier": e.cand.tier, "url": e.cand.url, "page_url": e.cand.page_url,
                    "domain": e.cand.domain, "title": e.cand.title, "snippet": e.cand.snippet,
                    "width": e.cand.width, "height": e.cand.height, "rank": e.cand.rank, "score": e.score,
                    "features": {**e.features, "_notes": e.notes}, "vetoes": e.vetoes,
                    "dhash": f"{e.dhash:016x}" if e.dhash is not None else None, "key": e.cand.key})
            self.store.finish(
                item.gtin, final, score=best.score if best else None, reason=reason, decided_by=decided_by,
                chosen_url=best.cand.url if best and final in ("matched", "uncertain") else "",
                chosen_key=best.cand.key if best and final in ("matched", "uncertain") else "",
                image_path=image_path)
            self._record(item, final, best.score if best else None, reason, queries, len(evs), time.time() - t0)
            return final
        except (BudgetExceeded, InterruptedError):
            self.store.release(gtin)
            if isinstance(sys.exc_info()[1], BudgetExceeded):
                self._budget_hit = True
                self.stop_event.set()
            raise
        except ProviderError:
            self.store.release(gtin)
            self.stop_event.set()
            raise
        except CacheMiss:
            self.store.release(gtin)
            return "pending"
        except Exception as e:
            attempts = self.store.get_item(gtin)["attempts"]
            if attempts >= self.cfg.run.max_attempts:
                self.store.finish(gtin, "failed", reason="error", error=f"{type(e).__name__}: {e}"[:300])
                self._record(item, "failed", None, f"{type(e).__name__}", queries, 0, time.time() - t0)
                return "failed"
            self.store.x("UPDATE items SET status='pending', error=?, lease_until=0 WHERE gtin=?",
                         (f"{type(e).__name__}: {e}"[:300], gtin))
            return "pending"

    # -- progress / logs -------------------------------------------------------------------------
    def _record(self, item: Item, status: str, score, reason: str, queries, n_cands: int, secs: float) -> None:
        with self._lock:
            self._done += 1
            if status in self._tick:
                self._tick[status] += 1
            if self._log_f:
                self._log_f.write(json.dumps({
                    "ts": round(time.time(), 3), "gtin": item.display, "status": status, "score": score,
                    "reason": reason, "queries": queries, "candidates": n_cands, "ms": int(secs * 1000)}) + "\n")
                self._log_f.flush()
            done = self._done
        if self.stop_after and done >= self.stop_after:
            self.stop_event.set()

    def _progress(self, total: int, final: bool = False) -> None:
        if self.quiet or not self.progress:
            return
        el = max(time.time() - self._t0, 1e-6)
        rate = self._done / el
        eta = (total - self._done) / rate if rate > 0 else 0
        t = self._tick
        line = (f"[{self._done}/{total}] matched={t['matched']} uncertain={t['uncertain']} unmatched={t['unmatched']} "
                f"failed={t['failed']} | {rate:.1f}/s ETA {int(eta)}s | credits={self.store.spent():.0f} "
                f"cache_hits={self.fetcher.stats.cache_hits} retries={self.fetcher.stats.retries} workers<={self.limiter.limit}")
        if sys.stdout.isatty():
            sys.stdout.write("\r" + line + ("\n" if final else ""))
        elif final or (self._done % max(1, min(100, total // 10)) == 0 and self._done != self._last_shown):
            self._last_shown = self._done
            sys.stdout.write(line + "\n")
        sys.stdout.flush()

    # run
    def run(self, retry_statuses: Sequence[str] = (), limit: Optional[int] = None,
            reload_input: bool = True) -> RunSummary:
        self.preflight()
        summary = RunSummary()
        if reload_input:
            summary.input_stats = self.load_input()
        if retry_statuses:
            self.store.reset_rescore(retry_statuses)
        counts = self.store.counts()
        searchable = sum(v for k, v in counts.items() if k not in ("invalid", "skipped"))
        self._judge_cap = int(math.floor(self.cfg.judge.max_judge_share * searchable + 1e-9))
        logs = self.out / "logs"
        logs.mkdir(exist_ok=True)
        self._log_f = open(logs / f"run-{time.strftime('%Y%m%d-%H%M%S')}.jsonl", "a", encoding="utf-8")
        old_handler = None
        if threading.current_thread() is threading.main_thread():
            def _sigint(signum, frame):
                if self.stop_event.is_set():
                    raise KeyboardInterrupt
                self.stop_event.set()
                if not self.quiet:
                    print("\nstop requested - finishing in-flight items, state is saved (run again to resume)")
            old_handler = signal.signal(signal.SIGINT, _sigint)
        self._t0 = time.time()
        try:
            for attempt_pass in range(self.cfg.run.max_attempts):
                todo = self.store.pending()
                if limit:
                    todo = todo[: max(0, limit - self._done)]
                if not todo or self.stop_event.is_set():
                    break
                total = self._done + len(todo)
                self._run_pass(todo, total)
                if attempt_pass < self.cfg.run.max_attempts - 1 and not self.stop_event.is_set():
                    time.sleep(0.2)
            self._progress(max(self._done, 1), final=True)
        finally:
            if old_handler is not None:
                signal.signal(signal.SIGINT, old_handler)
            self._log_f.close()
        summary.processed = self._done
        summary.counts = self.store.counts()
        summary.seconds = round(time.time() - self._t0, 2)
        summary.interrupted = self.stop_event.is_set() and not self._budget_hit
        summary.budget_exhausted = self._budget_hit
        summary.credits = self.store.spent()
        summary.judge_calls = self._n_judge
        st = self.fetcher.stats
        summary.http = {"requests": st.requests, "cache_hits": st.cache_hits, "retries": st.retries,
                        "throttled": st.throttled, "failures": st.failures, "bytes_in": st.bytes_in}
        self.store.set_meta("last_run", {
            "version": __version__, "finished": time.time(), "seconds": summary.seconds, "processed": summary.processed,
            "interrupted": summary.interrupted, "budget_exhausted": summary.budget_exhausted, "http": summary.http,
            "judge_calls": summary.judge_calls, "judge_cap": self._judge_cap, "workers": self.cfg.run.workers})
        return summary

    def _run_pass(self, todo: List[str], total: int) -> None:
        workers = max(1, self.cfg.run.workers)
        it = iter(todo)
        inflight: Dict[cf.Future, str] = {}
        last_print = 0.0
        with cf.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gtin") as ex:
            while True:
                while len(inflight) < workers * 2 and not self.stop_event.is_set():
                    g = next(it, None)
                    if g is None:
                        break
                    inflight[ex.submit(self.process, g)] = g
                if not inflight:
                    break
                done, _ = cf.wait(inflight, timeout=0.5, return_when=cf.FIRST_COMPLETED)
                for f in done:
                    inflight.pop(f)
                    try:
                        f.result()
                    except (BudgetExceeded, InterruptedError):
                        pass
                    except ProviderError:
                        self.stop_event.set()
                        raise
                if time.time() - last_print > 0.5:
                    self._progress(total)
                    last_print = time.time()
                if self.stop_event.is_set() and not inflight:
                    break

    def close(self) -> None:
        self.store.close()
