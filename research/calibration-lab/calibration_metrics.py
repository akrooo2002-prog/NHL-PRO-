#!/usr/bin/env python3
"""Diagnostic walk-forward calibration evaluator. No production writes/dependencies."""
import argparse
import json
import math
import random
from collections import defaultdict

EPS = 1e-6


def clamp(p):
    return max(EPS, min(1.0 - EPS, float(p)))


def metrics(rows):
    if not rows:
        return {"n": 0}
    n = len(rows)
    brier = sum((p-y)**2 for p, y in rows) / n
    logloss = -sum(y*math.log(clamp(p)) + (1-y)*math.log(1-clamp(p))
                   for p, y in rows) / n
    return {"n": n, "brier": round(brier, 6), "logloss": round(logloss, 6),
            "mean_probability": round(sum(p for p, _ in rows)/n, 6),
            "observed_rate": round(sum(y for _, y in rows)/n, 6)}


def fit_factor(rows, prior=8.0):
    if not rows:
        return 1.0
    return max(0.55, min(1.35,
        (sum(y for _, y in rows) + prior) / (sum(p for p, _ in rows) + prior)))


def logit(p):
    p = clamp(p)
    return math.log(p/(1-p))


def sigmoid(z):
    z = max(-30.0, min(30.0, z))
    return 1/(1+math.exp(-z))


def fit_platt(rows):
    if len(rows) < 60:
        return (1.0, 0.0)
    a, b = 1.0, 0.0
    n = len(rows)
    for _ in range(1500):
        ga = gb = 0.0
        for p, y in rows:
            d = sigmoid(a*logit(p)+b)-y
            ga += d*logit(p)
            gb += d
        a = max(0.4, min(1.6, a-0.025*(ga/n+0.01*(a-1))))
        b = max(-2, min(2, b-0.025*(gb/n+0.01*b)))
    return a, b


def apply_platt(p, params):
    a, b = params
    return max(0.005, min(0.995, sigmoid(a*logit(p)+b)))


def reliability(rows, bins=10):
    out = []
    for i in range(bins):
        lo, hi = i/bins, (i+1)/bins
        part = [(p,y) for p,y in rows if lo <= p < hi or (i == bins-1 and p == 1)]
        if part:
            out.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": len(part),
                        "predicted": round(sum(p for p,_ in part)/len(part), 4),
                        "observed": round(sum(y for _,y in part)/len(part), 4)})
    return out


def bootstrap_delta(raw_days, cal_days, reps=1000, seed=20261223):
    days = sorted(set(raw_days) & set(cal_days))
    if len(days) < 5:
        return None
    rng = random.Random(seed)
    deltas = []
    for _ in range(reps):
        sample = [rng.choice(days) for _ in days]
        raw = [r for d in sample for r in raw_days[d]]
        cal = [r for d in sample for r in cal_days[d]]
        deltas.append(metrics(cal)["brier"] - metrics(raw)["brier"])
    deltas.sort()
    return [round(deltas[int(.025*(len(deltas)-1))], 6),
            round(deltas[int(.975*(len(deltas)-1))], 6)]


def load(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("Le fichier doit contenir un tableau JSON de prédictions.")
    rows, seen = [], set()
    skipped = 0
    for x in data:
        try:
            day = str(x.get("date") or x.get("jour") or "")[:10]
            market = str(x.get("market") or x.get("mk") or "")
            p = float(x.get("prob", x.get("p")))
            hit = x.get("hit")
            if hit not in (0, 1, False, True) or len(day) != 10 or not market or not 0 <= p <= 1:
                skipped += 1
                continue
            key = (day, market, str(x.get("player_id") or x.get("joueur") or ""),
                   str(x.get("game_id") or x.get("matchId") or ""), p, int(hit))
            if key in seen:
                continue
            seen.add(key)
            rows.append((day, market, p, int(hit)))
        except (TypeError, ValueError):
            skipped += 1
    return sorted(rows), skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--min-train", type=int, default=100)
    ap.add_argument("--min-test", type=int, default=30)
    args = ap.parse_args()
    rows, skipped = load(args.input)
    grouped = defaultdict(list)
    for day, market, p, y in rows:
        grouped[market].append((day, p, y))
    print(f"Rows settled: {len(rows)} | ignored/invalid: {skipped}")
    print("Walk-forward: each test day uses only earlier settled observations.")
    for market, data in sorted(grouped.items()):
        days = sorted({d for d,_,_ in data})
        history = []
        raw_days, cal_days = defaultdict(list), defaultdict(list)
        for day in days:
            today = [(p,y) for d,p,y in data if d == day]
            if len(history) >= args.min_train:
                factor = fit_factor(history)
                platt = fit_platt(history)
                for p,y in today:
                    raw_days[day].append((clamp(p), y))
                    cal_days[day].append((apply_platt(clamp(p*factor), platt), y))
            history.extend(today)
        raw = [x for d in sorted(raw_days) for x in raw_days[d]]
        cal = [x for d in sorted(cal_days) for x in cal_days[d]]
        if len(raw) < args.min_test:
            print(f"\n{market}: insufficient OOS sample (n={len(raw)}).")
            continue
        ci = bootstrap_delta(raw_days, cal_days)
        print(f"\n{market}")
        print(" raw      ", json.dumps(metrics(raw)))
        print(" factor+Platt", json.dumps(metrics(cal)))
        print(" reliability", json.dumps(reliability(cal)))
        print(" delta Brier CI95% (calibrated - raw):", ci or "insufficient days")
        if ci and ci[1] < 0 and metrics(cal)["logloss"] < metrics(raw)["logloss"]:
            print(" status: candidate improvement; still requires independent holdout and robustness tests")
        else:
            print(" status: no demonstrated robust improvement; do not promote")


if __name__ == "__main__":
    main()
