import tempfile
import threading
import unittest
from pathlib import Path

import helpers
from gtinforge.budget import Budget, BudgetExceeded
from gtinforge.fetch import CacheMiss, Fetcher, Request, Response, TransportError, UnsafeURL, check_url
from gtinforge.resilience import AIMDLimiter, CircuitBreaker, TokenBucket, backoff_delay
from gtinforge.store import Store


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class ScriptedTransport:
    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def request(self, req, timeout=None, max_bytes=0):
        self.calls += 1
        item = self.script.pop(0) if self.script else Response(200, b"ok")
        if isinstance(item, Exception):
            raise item
        return item


def make_fetcher(script, budget_total=0.0, **kw):
    d = Path(tempfile.mkdtemp(prefix="gf-"))
    store = Store(d)
    budget = Budget(store, budget_total)
    tr = ScriptedTransport(script)
    f = Fetcher(tr, store, budget, max_attempts=4, base_delay=0.0, max_delay=0.0, sleep=lambda s: None, **kw)
    return f, tr, store


class ResilienceTests(unittest.TestCase):
    def test_token_bucket_paces(self):
        c = FakeClock()
        tb = TokenBucket(rate=2, burst=2, clock=c.now, sleep=c.sleep)
        for _ in range(2):
            tb.acquire()
        self.assertEqual(c.slept, [])
        tb.acquire()
        self.assertAlmostEqual(c.t, 0.5, places=2)

    def test_aimd(self):
        c = FakeClock()
        a = AIMDLimiter(10, minimum=2, maximum=12, grow_after=3, cooldown_s=1.0, clock=c.now)
        a.on_throttle()
        self.assertEqual(a.limit, 7)
        a.on_throttle()                       # same cooldown window: no second cut
        self.assertEqual(a.limit, 7)
        c.t += 2
        a.on_throttle()
        self.assertEqual(a.limit, 4)
        for _ in range(3):
            a.on_success()
        self.assertEqual(a.limit, 5)

    def test_circuit_breaker(self):
        c = FakeClock()
        b = CircuitBreaker(threshold=3, reset_s=10, clock=c.now)
        for _ in range(3):
            b.failure()
        self.assertFalse(b.allow())
        c.t += 11
        self.assertTrue(b.allow())

    def test_backoff_honours_retry_after(self):
        self.assertEqual(backoff_delay(3, 1.0, 30.0, retry_after=2.0), 2.0)
        self.assertLessEqual(backoff_delay(10, 1.0, 5.0), 5.0)


class FetcherTests(unittest.TestCase):
    def test_retry_then_success_and_cache(self):
        f, tr, store = make_fetcher([Response(503), Response(429, headers={"retry-after": "0"}), Response(200, b'{"a":1}', {"content-type": "application/json"})])
        r = f.fetch(Request("https://example.com/x"))
        self.assertEqual((r.status, tr.calls, f.stats.retries), (200, 3, 2))
        r2 = f.fetch(Request("https://example.com/x"))
        self.assertTrue(r2.from_cache)
        self.assertEqual(tr.calls, 3)                        # second call never hit the network

    def test_gives_up_after_max_attempts(self):
        f, tr, _ = make_fetcher([TransportError("boom")] * 10)
        with self.assertRaises(TransportError):
            f.fetch(Request("https://example.com/y"))
        self.assertEqual(tr.calls, 4)

    def test_negative_cache_404(self):
        f, tr, _ = make_fetcher([Response(404, b"nope")])
        f.fetch(Request("https://example.com/z"))
        f.fetch(Request("https://example.com/z"))
        self.assertEqual(tr.calls, 1)

    def test_budget_charged_only_on_success_and_capped(self):
        f, tr, store = make_fetcher([Response(503), Response(200, b"1"), Response(200, b"2"), Response(200, b"3")], budget_total=2)
        f.fetch(Request("https://a.example/1"), provider="p", cost=1)
        self.assertEqual(store.spent("p"), 1.0)             # the 503 was free
        f.fetch(Request("https://a.example/2"), provider="p", cost=1)
        with self.assertRaises(BudgetExceeded):
            f.fetch(Request("https://a.example/3"), provider="p", cost=1)
        self.assertEqual(store.spent(), 2.0)

    def test_cached_request_costs_nothing(self):
        f, tr, store = make_fetcher([Response(200, b"x")], budget_total=1)
        for _ in range(5):
            f.fetch(Request("https://a.example/same"), provider="p", cost=1)
        self.assertEqual(store.spent(), 1.0)

    def test_offline_mode(self):
        f, tr, _ = make_fetcher([Response(200, b"x")], offline=True)
        with self.assertRaises(CacheMiss):
            f.fetch(Request("https://a.example/q"))
        self.assertEqual(tr.calls, 0)

    def test_stop_event(self):
        ev = threading.Event()
        ev.set()
        f, _, _ = make_fetcher([], stop_event=ev)
        with self.assertRaises(InterruptedError):
            f.fetch(Request("https://a.example/s"))

    def test_ssrf_guard(self):
        for bad in ("file:///etc/passwd", "http://127.0.0.1/x", "http://10.0.0.5/", "http://localhost:8080/",
                    "http://169.254.169.254/latest/meta-data", "http://[::1]/", "ftp://x.com/a"):
            with self.assertRaises(UnsafeURL, msg=bad):
                check_url(bad)
        check_url("https://example.com/ok")
        check_url("http://localhost:8080/", allow_private=True)


if __name__ == "__main__":
    unittest.main()
