# SQLite (WAL) state store: items, candidates, HTTP cache, cost ledger
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  gtin TEXT PRIMARY KEY, display TEXT, title TEXT, brand TEXT, qty_text TEXT, extra_json TEXT,
  n_rows INTEGER DEFAULT 1, weight REAL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'pending', score REAL, reason TEXT, decided_by TEXT,
  chosen_url TEXT, chosen_key TEXT, image_path TEXT, attempts INTEGER DEFAULT 0, error TEXT,
  lease_until REAL DEFAULT 0, first_seen REAL, finished_at REAL, updated_at REAL);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE TABLE IF NOT EXISTS candidates(
  id INTEGER PRIMARY KEY AUTOINCREMENT, gtin TEXT NOT NULL, provider TEXT, tier TEXT, url TEXT NOT NULL,
  page_url TEXT, domain TEXT, title TEXT, snippet TEXT, width INTEGER, height INTEGER, rank INTEGER,
  score REAL, features_json TEXT, vetoes_json TEXT, dhash TEXT, key TEXT, UNIQUE(gtin, url));
CREATE INDEX IF NOT EXISTS idx_cand_gtin ON candidates(gtin);
CREATE TABLE IF NOT EXISTS http_cache(
  key TEXT PRIMARY KEY, status INTEGER, ctype TEXT, body BLOB, path TEXT, size INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, provider TEXT, kind TEXT, credits REAL, gtin TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""

TERMINAL = ("matched", "uncertain", "unmatched", "invalid", "skipped", "failed")


@dataclass
class CachedResponse:
    status: int
    body: bytes
    ctype: str = ""
    from_cache: bool = True


class Store:
    def __init__(self, out_dir: str | Path):
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "cache" / "blobs").mkdir(parents=True, exist_ok=True)
        self.db_path = self.out / "state.sqlite"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None, timeout=60)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)

    # low level
    def q(self, sql: str, args: Iterable = ()) -> List[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(args)).fetchall()

    def x(self, sql: str, args: Iterable = ()) -> None:
        with self._lock:
            self._db.execute(sql, tuple(args))

    def close(self) -> None:
        with self._lock:
            try:
                self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                self._db.close()

    # meta
    def set_meta(self, k: str, v: Any) -> None:
        self.x("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))

    def get_meta(self, k: str, default: Any = None) -> Any:
        r = self.q("SELECT v FROM meta WHERE k=?", (k,))
        return json.loads(r[0]["v"]) if r else default

    # items
    def save_items(self, rows: List[Dict[str, Any]]) -> int:
        # insert new items; existing ones keep their status (that is what makes resume work)
        now = time.time()
        added = 0
        with self._lock:
            self._db.execute("BEGIN")
            try:
                for r in rows:
                    cur = self._db.execute(
                        "INSERT OR IGNORE INTO items(gtin,display,title,brand,qty_text,extra_json,n_rows,weight,status,"
                        "first_seen,updated_at,reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (r["gtin"], r.get("display"), r.get("title"), r.get("brand"), r.get("qty_text"),
                         json.dumps(r.get("extra", {}), ensure_ascii=False), r.get("n_rows", 1), r.get("weight", 1),
                         r.get("status", "pending"), now, now, r.get("reason")))
                    added += cur.rowcount
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return added

    def pending(self, retry: Iterable[str] = ()) -> List[str]:
        retry = tuple(retry)
        now = time.time()
        sql = "SELECT gtin FROM items WHERE status='pending' OR (status='processing' AND lease_until<?)"
        args: List[Any] = [now]
        if retry:
            sql += " OR status IN (%s)" % ",".join("?" * len(retry))
            args += list(retry)
        sql += " ORDER BY weight DESC, gtin"
        return [r["gtin"] for r in self.q(sql, args)]

    def get_item(self, gtin: str) -> Optional[sqlite3.Row]:
        r = self.q("SELECT * FROM items WHERE gtin=?", (gtin,))
        return r[0] if r else None

    def claim(self, gtin: str, lease_s: float = 600) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE items SET status='processing', lease_until=?, attempts=attempts+1, updated_at=? "
                "WHERE gtin=?",
                (time.time() + lease_s, time.time(), gtin))
            return cur.rowcount == 1

    def release(self, gtin: str) -> None:
        self.x("UPDATE items SET status='pending', lease_until=0, attempts=MAX(attempts-1,0) WHERE gtin=? "
               "AND status='processing'", (gtin,))

    def finish(self, gtin: str, status: str, *, score: float | None = None, reason: str = "",
               decided_by: str = "rules", chosen_url: str = "", chosen_key: str = "",
               image_path: str = "", error: str = "") -> None:
        now = time.time()
        self.x("UPDATE items SET status=?, score=?, reason=?, decided_by=?, chosen_url=?, chosen_key=?, "
               "image_path=?, error=?, lease_until=0, finished_at=?, updated_at=? WHERE gtin=?",
               (status, score, reason, decided_by, chosen_url, chosen_key, image_path, error, now, now, gtin))

    def reset_rescore(self, statuses: Iterable[str]) -> int:
        statuses = tuple(statuses)
        with self._lock:
            cur = self._db.execute(
                "UPDATE items SET status='pending', lease_until=0 WHERE status IN (%s)" % ",".join("?" * len(statuses)),
                statuses)
            return cur.rowcount

    def counts(self) -> Dict[str, int]:
        return {r["status"]: r["n"] for r in self.q("SELECT status, COUNT(*) n FROM items GROUP BY status")}

    # candidates
    def save_candidate(self, gtin: str, c: Dict[str, Any]) -> None:
        self.x(
            "INSERT INTO candidates(gtin,provider,tier,url,page_url,domain,title,snippet,width,height,rank,score,"
            "features_json,vetoes_json,dhash,key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(gtin,url) DO UPDATE SET score=excluded.score, features_json=excluded.features_json, "
            "vetoes_json=excluded.vetoes_json, dhash=excluded.dhash, page_url=excluded.page_url, "
            "provider=COALESCE(candidates.provider,excluded.provider), key=excluded.key",
            (gtin, c.get("provider"), c.get("tier"), c["url"], c.get("page_url"), c.get("domain"), c.get("title"),
             c.get("snippet"), c.get("width"), c.get("height"), c.get("rank"), c.get("score"),
             json.dumps(c.get("features", {})), json.dumps(c.get("vetoes", [])), c.get("dhash"), c.get("key")))

    def cands_for(self, gtin: str) -> List[sqlite3.Row]:
        return self.q("SELECT * FROM candidates WHERE gtin=? ORDER BY COALESCE(score,-1) DESC, rank", (gtin,))

    # http cache
    def _blob_path(self, key: str) -> Path:
        return self.out / "cache" / "blobs" / key[:2] / f"{key}.bin"

    def cache_get(self, key: str) -> Optional[CachedResponse]:
        r = self.q("SELECT * FROM http_cache WHERE key=?", (key,))
        if not r:
            return None
        r = r[0]
        if r["path"]:
            p = self.out / r["path"]
            if not p.exists():
                return None
            body = p.read_bytes()
        else:
            body = zlib.decompress(r["body"]) if r["body"] else b""
        return CachedResponse(r["status"], body, r["ctype"] or "")

    def cache_put(self, key: str, status: int, body: bytes, ctype: str = "") -> None:
        path = None
        blob: Optional[bytes] = None
        if ctype.startswith("image/") or len(body) > 64_000:
            p = self._blob_path(key)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(body)
            os.replace(tmp, p)
            path = str(p.relative_to(self.out))
        else:
            blob = zlib.compress(body, 3)
        self.x("INSERT OR REPLACE INTO http_cache(key,status,ctype,body,path,size,created) VALUES(?,?,?,?,?,?,?)",
               (key, status, ctype, blob, path, len(body), time.time()))

    def cache_stats(self) -> Dict[str, Any]:
        r = self.q("SELECT COUNT(*) n, COALESCE(SUM(size),0) b FROM http_cache")[0]
        return {"entries": r["n"], "bytes": r["b"]}

    # ledger
    def spend(self, provider: str, kind: str, credits: float, gtin: str = "") -> None:
        self.x("INSERT INTO ledger(ts,provider,kind,credits,gtin) VALUES(?,?,?,?,?)",
               (time.time(), provider, kind, credits, gtin))

    def spent(self, provider: str | None = None) -> float:
        if provider:
            r = self.q("SELECT COALESCE(SUM(credits),0) s FROM ledger WHERE provider=?", (provider,))
        else:
            r = self.q("SELECT COALESCE(SUM(credits),0) s FROM ledger")
        return float(r[0]["s"])

    def ledger_sum(self) -> List[sqlite3.Row]:
        return self.q("SELECT provider, kind, COUNT(*) calls, SUM(credits) credits FROM ledger "
                      "GROUP BY provider, kind ORDER BY credits DESC")
