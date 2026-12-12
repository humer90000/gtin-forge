# rate limiting, adaptive concurrency (AIMD), circuit breaker, retry/backoff
from __future__ import annotations

import random
import threading
import time
from typing import Callable, Dict, Optional


class TokenBucket:
    # thread-safe token bucket. ``rate`` tokens/second, up to ``burst`` stored

    def __init__(self, rate: float, burst: Optional[float] = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rate = float(rate)
        self.burst = float(burst if burst is not None else max(1.0, rate))
        self._tokens = self.burst
        self._clock, self._sleep = clock, sleep
        self._t = clock()
        self._lock = threading.Lock()

    def acquire(self, n: float = 1.0) -> float:
        # block until ``n`` tokens are available; returns seconds waited
        if self.rate <= 0:
            return 0.0
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                self._tokens = min(self.burst, self._tokens + (now - self._t) * self.rate)
                self._t = now
                if self._tokens >= n:
                    self._tokens -= n
                    return waited
                need = (n - self._tokens) / self.rate
            self._sleep(need)
            waited += need


class HostLimiter:
    # one bucket per host so a slow shop never starves the others

    def __init__(self, default_rate: float, overrides: Optional[Dict[str, float]] = None):
        self.default_rate = default_rate
        self.overrides = overrides or {}
        self._b: Dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def acquire(self, host: str) -> float:
        with self._lock:
            b = self._b.get(host)
            if b is None:
                rate = self.overrides.get(host, self.default_rate)
                b = self._b[host] = TokenBucket(rate, max(1.0, rate))
        return b.acquire()


class AIMDLimiter:
    # adaptive concurrency: +1 after ``grow_after`` successes, x0.7 on throttling (429/503), once per cooldown

    def __init__(self, initial: int, minimum: int = 1, maximum: int = 32, grow_after: int = 5,
                 cooldown_s: float = 2.0, clock: Callable[[], float] = time.monotonic):
        self.limit = max(minimum, min(initial, maximum))
        self.minimum, self.maximum, self.grow_after = minimum, maximum, grow_after
        self.cooldown_s, self._clock, self._last_cut = cooldown_s, clock, -1e9
        self._active = 0
        self._ok = 0
        self.throttle_events = 0
        self._cv = threading.Condition()

    def __enter__(self):
        with self._cv:
            while self._active >= self.limit:
                self._cv.wait(0.5)
            self._active += 1
        return self

    def __exit__(self, *exc):
        with self._cv:
            self._active -= 1
            self._cv.notify()

    def on_success(self) -> None:
        with self._cv:
            self._ok += 1
            if self._ok >= self.grow_after and self.limit < self.maximum:
                self.limit += 1
                self._ok = 0
                self._cv.notify()

    def on_throttle(self) -> None:
        with self._cv:
            self.throttle_events += 1
            self._ok = 0
            now = self._clock()
            if now - self._last_cut >= self.cooldown_s:      # one cut per cooldown window, like TCP
                self._last_cut = now
                self.limit = max(self.minimum, int(self.limit * 0.7))


class CircuitOpen(RuntimeError):
    pass


class CircuitBreaker:
    # opens after ``threshold`` consecutive failures; half-opens after ``reset_s``

    def __init__(self, threshold: int = 8, reset_s: float = 30.0, clock: Callable[[], float] = time.monotonic):
        self.threshold, self.reset_s, self._clock = threshold, reset_s, clock
        self._fails = 0
        self._opened_at: Optional[float] = None
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return True
            if self._clock() - self._opened_at >= self.reset_s:
                self._opened_at = None      # half-open: let one wave through
                self._fails = self.threshold - 1
                return True
            return False

    def success(self) -> None:
        with self._lock:
            self._fails = 0
            self._opened_at = None

    def failure(self) -> None:
        with self._lock:
            self._fails += 1
            if self._fails >= self.threshold:
                self._opened_at = self._clock()

    @property
    def is_open(self) -> bool:
        return self._opened_at is not None


def backoff_delay(attempt: int, base: float, cap: float, retry_after: Optional[float] = None,
                  rng: random.Random | None = None) -> float:
    # exponential backoff with full jitter; honours Retry-After when the server sends it
    if retry_after is not None and retry_after >= 0:
        return min(retry_after, cap)
    r = rng or random
    return r.uniform(0, min(cap, base * (2 ** attempt)))
