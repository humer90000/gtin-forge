# accuracy measurement against a labelled truth file + weight calibration
from __future__ import annotations

import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np

from .config import Config
from .gtin import parse
from .scoring import DEFAULT_WEIGHTS
from .store import Store


def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def load_truth(path: Path) -> Dict[str, Dict[str, Any]]:
    truth: Dict[str, Dict[str, Any]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            g = parse(r["barcode"])
            if not g.ok:
                continue
            keys = {k for k in (r.get("correct_key") or "").split("|") if k}
            truth[g.value] = {"keys": keys, "scenario": r.get("scenario", ""), "verdict": r.get("verdict", "")}
    return truth


def evaluate(store: Store, truth_path: Path) -> Dict[str, Any]:
    truth = load_truth(truth_path)
    rows = store.q("SELECT gtin,status,chosen_key,reason,decided_by FROM items WHERE status IN ('matched','uncertain','unmatched')")
    tp = fp = 0
    positives = 0
    by_sc: Dict[str, Counter] = defaultdict(Counter)
    false_accepts: List[Dict[str, str]] = []
    by_decider = Counter()
    evaluated = 0
    for r in rows:
        t = truth.get(r["gtin"])
        if t is None:
            continue
        evaluated += 1
        has_good = bool(t["keys"]) or t["verdict"] == "ok"
        positives += has_good
        sc = t["scenario"] or "-"
        if r["status"] == "matched":
            ok = (r["chosen_key"] in t["keys"]) if t["keys"] or not t["verdict"] else t["verdict"] == "ok"
            tp += ok
            fp += (not ok)
            by_sc[sc]["matched_correct" if ok else "matched_wrong"] += 1
            by_decider[(r["decided_by"], ok)] += 1
            if not ok:
                false_accepts.append({"barcode": r["gtin"][-13:], "scenario": sc, "reason": r["reason"] or ""})
        elif r["status"] == "uncertain":
            by_sc[sc]["uncertain"] += 1
        else:
            by_sc[sc]["unmatched_missed" if has_good else "unmatched_ok"] += 1
        by_sc[sc]["n"] += 1
    matched = tp + fp
    lo, hi = wilson(tp, matched)
    res = {
        "evaluated": evaluated, "positives": positives, "matched": matched, "correct": tp, "wrong": fp,
        "precision": tp / matched if matched else None, "precision_ci95": [round(lo, 4), round(hi, 4)],
        "recall": tp / positives if positives else None,
        "coverage": matched / evaluated if evaluated else None,
        "uncertain": sum(c["uncertain"] for c in by_sc.values()),
        "by_scenario": {k: dict(v) for k, v in sorted(by_sc.items())},
        "false_accepts": false_accepts[:25],
        "by_decider": {f"{k[0]}:{'ok' if k[1] else 'wrong'}": v for k, v in by_decider.items()},
    }
    return res


def fmt_result(r: Dict[str, Any]) -> str:
    def pct(x):
        return "n/a" if x is None else f"{100 * x:.1f}%"
    lines = [
        f"evaluated items      : {r['evaluated']}  (with a correct image available: {r['positives']})",
        f"matched              : {r['matched']}  (correct {r['correct']}, wrong {r['wrong']})",
        f"precision of matched : {pct(r['precision'])}   95% CI {100 * r['precision_ci95'][0]:.1f}-{100 * r['precision_ci95'][1]:.1f}%",
        f"recall               : {pct(r['recall'])}",
        f"coverage (matched/all): {pct(r['coverage'])}   uncertain (to human/judge): {r['uncertain']}",
        "", f"{'scenario':<15}{'n':>5}{'ok':>6}{'WRONG':>7}{'uncert':>8}{'miss':>6}{'ok-none':>9}"]
    for k, v in r["by_scenario"].items():
        lines.append(f"{k:<15}{v.get('n', 0):>5}{v.get('matched_correct', 0):>6}{v.get('matched_wrong', 0):>7}"
                     f"{v.get('uncertain', 0):>8}{v.get('unmatched_missed', 0):>6}{v.get('unmatched_ok', 0):>9}")
    return "\n".join(lines)


def calibrate(store: Store, cfg: Config, truth_path: Path, iters: int = 4000, lr: float = 0.05, l2: float = 1e-3) -> Dict[str, Any]:
    # fit logistic weights on stored candidate features (no network). Vetoed candidates are excluded
    truth = load_truth(truth_path)
    names = [n for n in DEFAULT_WEIGHTS]
    X, y = [], []
    for g, t in truth.items():
        if not t["keys"] and not t["scenario"] and not t["verdict"]:
            pass
        for c in store.cands_for(g):
            if json.loads(c["vetoes_json"] or "[]"):
                continue
            feats = json.loads(c["features_json"] or "{}")
            X.append([float(feats.get(n, 0.0)) for n in names])
            y.append(1.0 if c["key"] in t["keys"] else 0.0)
    if len(X) < 30 or sum(y) < 5:
        return {"error": "not enough labelled candidates to calibrate"}
    X, y = np.array(X), np.array(y)
    cur_w = np.array([cfg.scoring.weights.get(n, DEFAULT_WEIGHTS[n]) for n in names])
    w, b = cur_w.copy(), cfg.scoring.bias

    def loss(w_, b_):
        p = 1 / (1 + np.exp(-np.clip(X @ w_ + b_, -30, 30)))
        return float(-np.mean(y * np.log(p + 1e-9) + (1 - y) * np.log(1 - p + 1e-9)))
    before = loss(w, b)
    vw, vb = np.zeros_like(w), 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(X @ w + b, -30, 30)))
        gw = X.T @ (p - y) / len(y) + l2 * (w - cur_w)
        gb = float(np.mean(p - y))
        vw, vb = 0.9 * vw - lr * gw, 0.9 * vb - lr * gb
        w, b = w + vw, b + vb
    return {"bias": round(float(b), 3), "weights": {n: round(float(v), 3) for n, v in zip(names, w)},
            "log_loss_before": round(before, 4), "log_loss_after": round(loss(w, b), 4), "samples": len(y)}
