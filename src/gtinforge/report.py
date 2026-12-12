# self-contained HTML report (inline SVG charts, embedded thumbnails; no JS, no external assets)
from __future__ import annotations

import base64
import html
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__, images
from .config import Config
from .fetch import Request
from .store import Store

COL = {"matched": "#16a34a", "uncertain": "#d97706", "unmatched": "#64748b", "invalid": "#dc2626",
       "skipped": "#94a3b8", "failed": "#b91c1c", "pending": "#cbd5e1", "processing": "#60a5fa"}
REASON_LABEL = {
    "qty_mismatch": "wrong pack size", "multipack": "multipack / bundle", "blacklisted_domain": "stock / blocked domain",
    "watermark": "watermark", "low_res": "low resolution", "not_packshot": "not a clean product shot", "barcode_photo": "photo of the barcode", "broken_image": "broken image file",
    "gtin_conflict": "page shows a different GTIN", "no_candidates": "nothing found", "no_relevant_candidates": "only unrelated results",
    "low_confidence": "low confidence", "gray_zone": "gray zone (needs review)", "judge_cap_hit": "judge cap reached",
    "judge_unsure": "judge unsure", "judge_no": "judge said no", "fetch_failed": "image download failed",
    "restricted_code": "in-store code (not searchable)", "bad_checksum": "bad checksum", "excel_scientific": "Excel-mangled barcode",
    "bad_length": "wrong length", "non_numeric": "not numeric", "empty": "empty", "too_long": "too long"}


def e(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def thumb_uri(store: Store, url: str, px: int = 150) -> str:
    hit = store.cache_get(Request(url).cache_key())
    if not hit or hit.status != 200:
        return ""
    try:
        return "data:image/webp;base64," + base64.b64encode(images.thumb_bytes(hit.body, px)).decode()
    except Exception:
        return ""


def file_uri(path: Path) -> str:
    try:
        return "data:image/webp;base64," + base64.b64encode(path.read_bytes()).decode()
    except OSError:
        return ""


# ---- tiny SVG chart helpers ---------------------------------------------------------------------------
def hbar(rows: List[tuple], width: int = 520, color: str = "#2563eb") -> str:
    if not rows:
        return "<p class=muted>no data</p>"
    mx = max(v for _, v, *_ in rows) or 1
    h = 26
    out = [f'<svg viewBox="0 0 {width} {h * len(rows) + 4}" role="img" width="100%">']
    for i, row in enumerate(rows):
        label, v = row[0], row[1]
        c = row[2] if len(row) > 2 else color
        y = i * h + 2
        bw = (width - 230) * v / mx
        out.append(f'<text x="0" y="{y + 16}" class="lb">{e(label)}</text>'
                   f'<rect x="200" y="{y + 3}" width="{max(bw, 1):.1f}" height="16" rx="3" fill="{c}"/>'
                   f'<text x="{206 + bw:.1f}" y="{y + 16}" class="vl">{v:,}</text>')
    out.append("</svg>")
    return "".join(out)


def histogram(values: List[float], bins: int = 20, width: int = 520, height: int = 130, color="#2563eb",
              marks: Optional[Dict[str, float]] = None) -> str:
    if not values:
        return "<p class=muted>no data</p>"
    counts = [0] * bins
    for v in values:
        counts[min(bins - 1, int(v * bins))] += 1
    mx = max(counts) or 1
    bw = (width - 20) / bins
    out = [f'<svg viewBox="0 0 {width} {height + 28}" width="100%" role="img">']
    for i, c in enumerate(counts):
        h = (height - 10) * c / mx
        out.append(f'<rect x="{10 + i * bw + 1:.1f}" y="{height - h:.1f}" width="{bw - 2:.1f}" height="{h:.1f}" rx="2" fill="{color}"/>')
    for lab, v in (marks or {}).items():
        x = 10 + v * (width - 20)
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="0" y2="{height}" stroke="#0f172a" stroke-dasharray="4 3"/>'
                   f'<text x="{x + 4:.1f}" y="12" class="lb">{e(lab)} {v:.2f}</text>')
    out.append(f'<text x="10" y="{height + 18}" class="lb">score 0</text><text x="{width - 50}" y="{height + 18}" class="lb">1.0</text></svg>')
    return "".join(out)


def stacked(parts: List[tuple], width: int = 1000) -> str:
    tot = sum(v for _, v, _ in parts) or 1
    x = 0.0
    out = [f'<svg viewBox="0 0 {width} 46" width="100%" role="img">']
    for label, v, c in parts:
        w = width * v / tot
        if w < 0.5:
            continue
        out.append(f'<rect x="{x:.1f}" y="0" width="{w:.1f}" height="30" fill="{c}"><title>{e(label)}: {v}</title></rect>')
        if w > 70:
            out.append(f'<text x="{x + 8:.1f}" y="20" fill="#fff" class="seg">{e(label)} {100 * v / tot:.0f}%</text>')
        x += w
    out.append("</svg>")
    return "".join(out)


CSS = """
:root{--bg:#f8fafc;--card:#fff;--ink:#0f172a;--mut:#64748b;--line:#e2e8f0;--acc:#2563eb}
@media (prefers-color-scheme:dark){:root{--bg:#0b1220;--card:#111a2e;--ink:#e5edf9;--mut:#94a3b8;--line:#22304d;--acc:#60a5fa}}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 Inter,system-ui,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
.wrap{max-width:1180px;margin:0 auto;padding:28px 22px 60px}h1{font-size:26px;margin:0 0 4px}h2{font-size:17px;margin:0 0 12px}
.sub{color:var(--mut);margin:0 0 22px}.grid{display:grid;gap:16px}.g4{grid-template-columns:repeat(4,1fr)}.g2{grid-template-columns:1fr 1fr}
@media(max-width:860px){.g4{grid-template-columns:1fr 1fr}.g2{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px}
.kpi b{display:block;font-size:30px;line-height:1.1;letter-spacing:-.5px}.kpi span{color:var(--mut);font-size:13px}
.kpi small{display:block;color:var(--mut);margin-top:4px}
svg .lb{font:12px Inter,system-ui,sans-serif;fill:var(--mut)}svg .vl{font:600 12px Inter,system-ui,sans-serif;fill:var(--ink)}svg .seg{font:600 12px Inter,sans-serif}
table{width:100%;border-collapse:collapse;font-size:13.5px}th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left}th{color:var(--mut);font-weight:600}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}.muted{color:var(--mut)}.pill{display:inline-block;padding:1px 9px;border-radius:99px;font-size:12px;font-weight:600;color:#fff}
.gal{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}.it{border:1px solid var(--line);border-radius:10px;padding:8px;background:var(--card)}
.it img,.ph{width:100%;aspect-ratio:1;object-fit:contain;background:#fff;border-radius:6px;display:block}.ph{background:var(--line)}
.it p{margin:6px 0 0;font-size:12px;line-height:1.35}.it .t{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ok{color:#16a34a}.bad{color:#dc2626}code{background:var(--line);padding:1px 6px;border-radius:5px;font-size:12.5px}
footer{margin-top:30px;color:var(--mut);font-size:12.5px}
"""


def kpi(value: str, label: str, note: str = "") -> str:
    return f'<div class="card kpi"><b>{value}</b><span>{label}</span>{f"<small>{note}</small>" if note else ""}</div>'


def build_report(store: Store, cfg: Config, truth: Optional[str] = None, name: str = "report.html") -> Path:
    from . import bench
    counts = store.counts()
    total = sum(counts.values())
    searchable = sum(v for k, v in counts.items() if k not in ("invalid", "skipped"))
    matched = counts.get("matched", 0)
    last = store.get_meta("last_run", {}) or {}
    inp = store.get_meta("input_stats", {}) or {}
    credits = store.spent()
    ledger = store.ledger_sum()
    decided = Counter(r["decided_by"] for r in store.q("SELECT decided_by FROM items WHERE status='matched'"))
    judge_calls = sum(r["calls"] for r in ledger if r["provider"] == "judge")
    http = last.get("http", {})
    req, hits = http.get("requests", 0), http.get("cache_hits", 0)
    secs = last.get("seconds") or 0
    css_c = lambda k: COL.get(k, "#999")

    parts = [f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
             f"<title>gtin-forge report</title><style>{CSS}</style><body><div class=wrap>",
             "<h1>Barcode image pipeline - run report</h1>",
             f"<p class=sub>{e(time.strftime('%Y-%m-%d %H:%M'))} &middot; gtin-forge {e(__version__)} &middot; "
             f"{total:,} catalogue entries &middot; transport: <code>{e(cfg.run.transport)}</code></p>"]
    # KPIs
    parts.append('<div class="grid g4">')
    parts.append(kpi(f"{100 * matched / max(searchable, 1):.1f}%", "matched (of searchable)",
                     f"{matched:,} of {searchable:,} unique barcodes"))
    parts.append(kpi(f"{credits / max(matched, 1):.2f}", "credits per matched image", f"{credits:,.0f} credits in total"))
    parts.append(kpi(f"{100 * hits / max(hits + req, 1):.0f}%", "requests served from cache",
                     f"{req:,} network requests, {http.get('retries', 0):,} retries"))
    parts.append(kpi(f"{judge_calls}", "judge calls",
                     f"{100 * judge_calls / max(searchable, 1):.1f}% of items (cap {100 * cfg.judge.max_judge_share:.0f}%)"))
    parts.append("</div><br>")
    # outcome bar
    order = ["matched", "uncertain", "unmatched", "failed", "invalid", "skipped", "pending"]
    seg = [(k, counts[k], css_c(k)) for k in order if counts.get(k)]
    parts.append(f'<div class=card><h2>Outcome</h2>{stacked(seg)}'
                 f'<p class=muted>invalid = failed barcode validation (checksum/format) &middot; skipped = in-store codes that no web source can know</p></div><br>')
    # accuracy
    if truth:
        res = bench.evaluate(store, cfg.resolve(truth))
        pr = res["precision"]
        lo, hi = res["precision_ci95"]
        rows = "".join(f"<tr><td>{e(k)}</td><td class=n>{v.get('n', 0)}</td><td class='n ok'>{v.get('matched_correct', 0)}</td>"
                       f"<td class='n bad'>{v.get('matched_wrong', 0)}</td><td class=n>{v.get('uncertain', 0)}</td>"
                       f"<td class=n>{v.get('unmatched_ok', 0)}</td><td class=n>{v.get('unmatched_missed', 0)}</td></tr>"
                       for k, v in res["by_scenario"].items())
        k_prec = kpi(f"{100 * pr:.1f}%" if pr is not None else "n/a", "precision of matched",
                     f"95% CI {100 * lo:.1f}-{100 * hi:.1f}%")
        k_rec = kpi(f"{100 * (res['recall'] or 0):.1f}%", "recall", "correct matches / items that have a good image")
        k_wrong = kpi(str(res["wrong"]), "wrong images accepted", f"of {res['matched']} matched")
        parts.append(
            f'<div class=card><h2>Measured accuracy (against truth file)</h2><div class="grid g4">'
            f'{k_prec}{k_rec}{k_wrong}'
            f'{kpi(str(res["uncertain"]), "sent to review", "gray zone, not guessed")}</div>'
            f'<br><table><tr><th>scenario (synthetic demo)</th><th class=n>items</th><th class=n>correct match</th><th class=n>wrong match</th>'
            f'<th class=n>uncertain</th><th class=n>correctly rejected</th><th class=n>missed</th></tr>{rows}</table>'
            f'<p class=muted>Demo numbers come from a synthetic catalogue and simulated web with injected traps (wrong sizes, '
            f'multipacks, watermarks...). They demonstrate the mechanism; measure your own data with <code>gtinforge bench</code>.</p></div><br>')
    # reasons + scores
    reasons = Counter()
    for r in store.q("SELECT status, reason FROM items WHERE status IN ('unmatched','uncertain','invalid','skipped')"):
        reasons[(r["status"], r["reason"] or "-")] += 1
    rr = [(f"{REASON_LABEL.get(k[1], k[1])}", v, css_c(k[0])) for k, v in reasons.most_common(12)]
    scores = [r["score"] for r in store.q("SELECT score FROM items WHERE score IS NOT NULL AND status IN ('matched','uncertain','unmatched')")]
    parts.append(f'<div class="grid g2"><div class=card><h2>Why items were not matched</h2>{hbar(rr)}</div>'
                 f'<div class=card><h2>Best-candidate score distribution</h2>'
                 f'{histogram(scores, marks={"reject": cfg.scoring.reject, "accept": cfg.scoring.accept})}'
                 f'<p class=muted>Below <b>reject</b>: unmatched &middot; between: gray zone (judge / human) &middot; above <b>accept</b>: matched by rules.</p></div></div><br>')
    # cost
    lrows = "".join(f"<tr><td>{e(r['provider'])}</td><td>{e(r['kind'])}</td><td class=n>{r['calls']:,}</td><td class=n>{r['credits']:,.0f}</td></tr>" for r in ledger)
    dec = ", ".join(f"{k}: {v:,}" for k, v in decided.items())
    parts.append(f'<div class="grid g2"><div class=card><h2>Cost ledger</h2><table><tr><th>provider</th><th>kind</th><th class=n>paid calls</th><th class=n>credits</th></tr>{lrows}</table>'
                 f'<p class=muted>Matched decided by: {e(dec) or "-"}. Early stop: once a candidate is confident, later cascade steps are never called.</p></div>'
                 f'<div class=card><h2>Run &amp; input</h2><table>'
                 f'<tr><td>wall time</td><td class=n>{secs:,.1f} s ({(last.get("processed", 0) / secs if secs else 0):.1f} items/s)</td></tr>'
                 f'<tr><td>rows read / unique valid</td><td class=n>{inp.get("rows", 0):,} / {inp.get("unique_valid", 0):,}</td></tr>'
                 f'<tr><td>duplicate rows merged</td><td class=n>{inp.get("duplicates_merged", 0):,}</td></tr>'
                 f'<tr><td>invalid barcodes</td><td class=n>{inp.get("invalid", 0):,}</td></tr>'
                 f'<tr><td>in-store codes skipped</td><td class=n>{inp.get("restricted", 0):,}</td></tr>'
                 f'<tr><td>zero-padded repairs</td><td class=n>{inp.get("zero_padded", 0):,}</td></tr>'
                 f'<tr><td>throttled (429/503) &rarr; retried</td><td class=n>{http.get("throttled", 0):,}</td></tr>'
                 f'<tr><td>data downloaded</td><td class=n>{http.get("bytes_in", 0) / 1e6:,.1f} MB</td></tr></table></div></div><br>')
    # domains
    dom = Counter()
    for r in store.q("SELECT c.domain d FROM items i JOIN candidates c ON c.gtin=i.gtin AND c.url=i.chosen_url WHERE i.status='matched'"):
        dom[r["d"]] += 1
    parts.append(f'<div class=card><h2>Source domains of matched images</h2>{hbar([(d, n) for d, n in dom.most_common(8)], color="#16a34a")}</div><br>')

    # galleries
    def gallery(title: str, rows_sql: str, kind: str) -> str:
        cells = []
        for r in store.q(rows_sql):
            if kind == "matched":
                src = file_uri(store.out / (r["image_path"] or "").replace("_1000.", "_120.")) if r["image_path"] else ""
            else:
                src = thumb_uri(store, r["chosen_url"]) if r["chosen_url"] else ""
            img = f'<img alt="" src="{src}">' if src else '<div class=ph></div>'
            note = f'<span class=muted>score {r["score"]:.2f}</span>' if r["score"] is not None else ""
            lab = REASON_LABEL.get(r["reason"] or "", r["reason"] or "")
            cells.append(f'<div class=it>{img}<p class=t title="{e(r["title"])}">{e(r["title"])}</p>'
                         f'<p><code>{e(r["display"])}</code></p><p>{e(lab if kind != "matched" else (r["decided_by"] or ""))} {note}</p></div>')
        return f'<div class=card><h2>{title}</h2><div class=gal>{"".join(cells) or "<span class=muted>none</span>"}</div></div><br>'
    base = "SELECT title,display,score,reason,decided_by,chosen_url,image_path FROM items WHERE status='%s' ORDER BY %s LIMIT %d"
    parts.append(gallery("Matched (sample, 120 px WebP as exported)", base % ("matched", "weight DESC, gtin", 18), "matched"))
    parts.append(gallery("Uncertain - best candidate shown (review queue)", base % ("uncertain", "score DESC", 12), "uncertain"))
    parts.append(gallery("Unmatched with best candidate (why it was rejected)",
                         "SELECT title,display,score,reason,decided_by,(SELECT url FROM candidates c WHERE c.gtin=items.gtin ORDER BY (c.vetoes_json='[]') DESC, c.score DESC LIMIT 1) chosen_url,'' image_path FROM items WHERE status='unmatched' AND reason NOT IN ('no_candidates','no_relevant_candidates') ORDER BY weight DESC, gtin LIMIT 12", "unmatched"))
    parts.append(f"<footer>Generated by gtin-forge {e(__version__)}. Config hash is stored in exports/manifest.json.</footer></div></body></html>")
    out = store.out / name
    out.write_text("".join(parts), encoding="utf-8")
    return out
