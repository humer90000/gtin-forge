# HTTP layer: SSRF-safe transport, persistent cache, retries, rate limits, circuit breaker, budget
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, Optional
from urllib.robotparser import RobotFileParser

from .budget import Budget
from .resilience import AIMDLimiter, CircuitBreaker, CircuitOpen, HostLimiter, backoff_delay
from .store import Store

log = logging.getLogger("gtinforge.fetch")

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
NEGATIVE_CACHE_STATUS = {404, 410}


class TransportError(IOError):
    pass


class CacheMiss(RuntimeError):
    # raised in offline mode when a request would need the network
    pass


class UnsafeURL(ValueError):
    pass


@dataclass
class Request:
    url: str
    method: str = "GET"
    headers: Dict[str, str] = field(default_factory=dict)
    body: Optional[bytes] = None

    def cache_key(self) -> str:
        h = hashlib.sha256()
        h.update(self.method.encode() + b"|" + self.url.encode() + b"|" + (self.body or b""))
        return h.hexdigest()


@dataclass
class Response:
    status: int
    body: bytes = b""
    headers: Dict[str, str] = field(default_factory=dict)
    from_cache: bool = False

    @property
    def ctype(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    def json(self):
        return json.loads(self.body.decode("utf-8", "replace"))

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


def check_url(url: str, *, allow_private: bool = False) -> None:
    # reject non-http(s) URLs and literal private/loopback addresses (SSRF guard)
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https"):
        raise UnsafeURL(f"scheme not allowed: {p.scheme!r}")
    host = (p.hostname or "").lower()
    if not host:
        raise UnsafeURL("no host")
    if allow_private:
        return
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        raise UnsafeURL(f"private host: {host}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        raise UnsafeURL(f"private address: {host}")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private: bool):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, allow_private=self.allow_private)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibTransport:
    # default transport (stdlib only). Enforces size limits and the SSRF guard incl. DNS results
    pass

    def __init__(self, timeout: float = 20.0, allow_private: bool = False):
        self.timeout, self.allow_private = timeout, allow_private
        self._opener = urllib.request.build_opener(_SafeRedirect(allow_private))

    def _resolve_check(self, url: str) -> None:
        if self.allow_private:
            return
        host = urllib.parse.urlsplit(url).hostname or ""
        try:
            ipaddress.ip_address(host)
            return
        except ValueError:
            pass
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror as e:
            raise TransportError(f"dns: {e}") from e
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise UnsafeURL(f"{host} resolves to private address {ip}")

    def request(self, req: Request, timeout: float | None = None, max_bytes: int = 8_000_000) -> Response:
        check_url(req.url, allow_private=self.allow_private)
        self._resolve_check(req.url)
        r = urllib.request.Request(req.url, data=req.body, method=req.method, headers=req.headers)
        try:
            with self._opener.open(r, timeout=timeout or self.timeout) as resp:
                body = resp.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise TransportError(f"response larger than {max_bytes} bytes")
                return Response(resp.status, body, {k.lower(): v for k, v in resp.headers.items()})
        except urllib.error.HTTPError as e:
            return Response(e.code, e.read(65536) if e.fp else b"", {k.lower(): v for k, v in e.headers.items()})
        except (urllib.error.URLError, socket.timeout, ConnectionError, TimeoutError) as e:
            raise TransportError(str(e)) from e


@dataclass
class NetStats:
    requests: int = 0
    cache_hits: int = 0
    retries: int = 0
    throttled: int = 0
    failures: int = 0
    bytes_in: int = 0
    wait_s: float = 0.0


class Fetcher:
    # everything that touches the network goes through here
    pass

    def __init__(self, transport, store: Store, budget: Budget, *, limiter: AIMDLimiter | None = None,
                 host_limiter: HostLimiter | None = None, max_attempts: int = 3, base_delay: float = 0.5,
                 max_delay: float = 20.0, user_agent: str = "gtin-forge", timeout: float = 20.0,
                 offline: bool = False, sleep=time.sleep, stop_event: threading.Event | None = None):
        self.transport, self.store, self.budget = transport, store, budget
        self.limiter = limiter or AIMDLimiter(8)
        self.hosts = host_limiter or HostLimiter(50.0)
        self.max_attempts, self.base_delay, self.max_delay = max_attempts, base_delay, max_delay
        self.user_agent, self.timeout, self.offline, self._sleep = user_agent, timeout, offline, sleep
        self.stop_event = stop_event or threading.Event()
        self.stats = NetStats()
        self._breakers: Dict[str, CircuitBreaker] = {}
        self._lock = threading.Lock()

    def _breaker(self, host: str) -> CircuitBreaker:
        with self._lock:
            return self._breakers.setdefault(host, CircuitBreaker())

    def _bump(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self.stats, k, getattr(self.stats, k) + v)

    def fetch(self, req: Request, *, provider: str = "web", kind: str = "page", cost: float = 0.0,
              gtin: str = "", cache: bool = True, max_bytes: int = 8_000_000) -> Response:
        key = req.cache_key()
        if cache:
            hit = self.store.cache_get(key)
            if hit is not None:
                self._bump(cache_hits=1)
                return Response(hit.status, hit.body, {"content-type": hit.ctype}, from_cache=True)
        if self.offline:
            raise CacheMiss(req.url)
        host = urllib.parse.urlsplit(req.url).hostname or ""
        breaker = self._breaker(host)
        req.headers.setdefault("User-Agent", self.user_agent)
        last_err: Exception | None = None
        for attempt in range(self.max_attempts):
            if self.stop_event.is_set():
                raise InterruptedError("stop requested")
            if not breaker.allow():
                raise CircuitOpen(f"circuit open for {host}")
            self.budget.reserve(provider, cost)
            try:
                with self.limiter:
                    self._bump(wait_s=self.hosts.acquire(host))
                    self._bump(requests=1)
                    resp = self.transport.request(req, timeout=self.timeout, max_bytes=max_bytes)
            except (TransportError, socket.timeout) as e:
                self.budget.release(provider, cost)
                last_err = e
                breaker.failure()
                self.limiter.on_throttle()
                self._bump(retries=1)
                self._sleep(backoff_delay(attempt, self.base_delay, self.max_delay))
                continue
            except BaseException:
                self.budget.release(provider, cost)
                raise
            if resp.status in RETRY_STATUS:
                self.budget.release(provider, cost)
                breaker.failure()
                if resp.status in (429, 503):
                    self.limiter.on_throttle()
                    self._bump(throttled=1)
                ra = resp.headers.get("retry-after")
                try:
                    ra_f = float(ra) if ra is not None else None
                except ValueError:
                    ra_f = None
                last_err = TransportError(f"HTTP {resp.status}")
                self._bump(retries=1)
                if attempt < self.max_attempts - 1:
                    self._sleep(backoff_delay(attempt, self.base_delay, self.max_delay, ra_f))
                continue
            breaker.success()
            self.limiter.on_success()
            if 200 <= resp.status < 300:
                self.budget.commit(provider, cost, kind, gtin)
            else:
                self.budget.release(provider, cost)
            self._bump(bytes_in=len(resp.body))
            if cache and (200 <= resp.status < 300 or resp.status in NEGATIVE_CACHE_STATUS):
                self.store.cache_put(key, resp.status, resp.body, resp.ctype)
            return resp
        self._bump(failures=1)
        raise TransportError(f"{req.method} {req.url}: giving up after {self.max_attempts} attempts ({last_err})")


class RobotsGuard:
    # honours robots.txt for third-party pages/images. Unreadable robots.txt => allowed
    pass

    def __init__(self, fetcher: Fetcher, user_agent: str, enabled: bool = True):
        self.fetcher, self.ua, self.enabled = fetcher, user_agent, enabled
        self._rp: Dict[str, Optional[RobotFileParser]] = {}
        self._lock = threading.Lock()

    def allowed(self, url: str) -> bool:
        if not self.enabled:
            return True
        p = urllib.parse.urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}"
        with self._lock:
            if origin not in self._rp:
                rp: Optional[RobotFileParser] = None
                try:
                    r = self.fetcher.fetch(Request(origin + "/robots.txt"), provider="robots", kind="robots",
                                           max_bytes=300_000)
                    if r.status == 200:
                        rp = RobotFileParser()
                        rp.parse(r.text().splitlines())
                except Exception as e:
                    log.debug("robots.txt unavailable for %s: %s", origin, e)
                self._rp[origin] = rp
            rp = self._rp[origin]
        return True if rp is None else rp.can_fetch(self.ua, url)
