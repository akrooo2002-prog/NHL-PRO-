#!/usr/bin/env python3
"""Audit de calibration chronologique hors échantillon (stdlib uniquement).

Les plis sont construits par dates de match, jamais par lignes joueurs, afin
qu'un même match ne soit pas réparti entre apprentissage et test.
"""
import argparse
import json
import math
from collections import defaultdict


MARKETS = {
    "goal": ("p_goal", "goal"),
    "assist": ("p_assist", "assist"),
    "point": ("p_point", "point"),
}


def fit_isotonic(pairs):
    # Agréger d'abord les probabilités identiques : une même entrée doit
    # toujours recevoir exactement la même probabilité calibrée.
    grouped = defaultdict(lambda: [0, 0])
    for x, y in pairs:
        grouped[float(x)][0] += int(y)
        grouped[float(x)][1] += 1
    blocks = []
    for x in sorted(grouped):
        positives, count = grouped[x]
        blocks.append([x, x, positives, count])
        while len(blocks) >= 2:
            a, b = blocks[-2], blocks[-1]
            if a[2] / a[3] <= b[2] / b[3]:
                break
            blocks[-2:] = [[a[0], b[1], a[2] + b[2], a[3] + b[3]]]
    return blocks


def predict(blocks, p):
    if not blocks:
        return min(1.0, max(0.0, p))
    for lo, hi, positives, count in blocks:
        if p <= hi:
            return positives / count
    positives, count = blocks[-1][2:]
    return positives / count


def scores(rows, pkey, ykey):
    n = len(rows)
    if not n:
        return {"n": 0}
    eps = 1e-12
    ps = [min(1-eps, max(eps, float(r[pkey]))) for r in rows]
    ys = [int(r[ykey]) for r in rows]
    brier = sum((p-y)**2 for p, y in zip(ps, ys)) / n
    logloss = -sum(y*math.log(p)+(1-y)*math.log(1-p)
                   for p, y in zip(ps, ys)) / n
    bins = [[] for _ in range(10)]
    for p, y in zip(ps, ys):
        bins[min(9, int(p*10))].append((p, y))
    ece = sum(len(bucket)/n * abs(
        sum(p for p, _ in bucket)/len(bucket) -
        sum(y for _, y in bucket)/len(bucket))
        for bucket in bins if bucket)
    return {
        "n": n,
        "brier": round(brier, 6),
        "logloss": round(logloss, 6),
        "ece10": round(ece, 6),
        "mean_probability": round(sum(ps)/n, 6),
        "observed_rate": round(sum(ys)/n, 6),
    }


def flatten_games(games):
    out = []
    for game in games:
        for player in game.get("players", []):
            row = dict(player)
            row["date"] = game.get("date", "")
            out.append(row)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/backtest_engine.json")
    ap.add_argument("--out", default="data/calibration_audit.json")
    args = ap.parse_args()
    with open(args.input, encoding="utf-8") as f:
        source = json.load(f)
    games = sorted(source.get("games", []), key=lambda g: g.get("date", ""))
    dates = sorted({g.get("date", "") for g in games if g.get("date")})
    folds = []
    # Trois tests chronologiques successifs, avec fenêtre d'apprentissage
    # croissante. Les frontières sont définies au niveau des journées.
    for train_fraction, test_fraction in ((0.40, 0.60), (0.60, 0.80), (0.80, 1.00)):
        train_end = max(1, int(len(dates) * train_fraction))
        test_end = max(train_end + 1, int(len(dates) * test_fraction))
        train_dates = set(dates[:train_end])
        test_dates = set(dates[train_end:test_end])
        if not test_dates:
            continue
        train_rows = [r for r in flatten_games(games) if r["date"] in train_dates]
        test_rows = [r for r in flatten_games(games) if r["date"] in test_dates]
        fold = {
            "train_start": dates[0],
            "train_end": dates[train_end-1],
            "test_start": min(test_dates),
            "test_end": max(test_dates),
            "markets": {},
        }
        for market, (pkey, ykey) in MARKETS.items():
            train = [r for r in train_rows if pkey in r and ykey in r]
            test = [r for r in test_rows if pkey in r and ykey in r]
            model = fit_isotonic([(r[pkey], r[ykey]) for r in train])
            calibrated = [
                {**r, pkey: predict(model, float(r[pkey]))}
                for r in test
            ]
            fold["markets"][market] = {
                "raw": scores(test, pkey, ykey),
                "isotonic": scores(calibrated, pkey, ykey),
                "training_observations": len(train),
            }
        folds.append(fold)

    pooled = {}
    all_rows = flatten_games(games)
    for market, (pkey, ykey) in MARKETS.items():
        raw_parts, iso_parts = [], []
        for fold in folds:
            train_dates = {d for d in dates if d <= fold["train_end"]}
            test_dates = {d for d in dates
                          if fold["test_start"] <= d <= fold["test_end"]}
            train = [r for r in all_rows if r["date"] in train_dates
                     and pkey in r and ykey in r]
            test = [r for r in all_rows if r["date"] in test_dates
                    and pkey in r and ykey in r]
            model = fit_isotonic([(r[pkey], r[ykey]) for r in train])
            raw_parts.extend(test)
            iso_parts.extend([{**r, pkey: predict(model, float(r[pkey]))}
                              for r in test])
        pooled[market] = {
            "raw": scores(raw_parts, pkey, ykey),
            "isotonic": scores(iso_parts, pkey, ykey),
        }

    result = {
        "method": "expanding_chronological_isotonic_oof",
        "source_method": source.get("method"),
        "games_evaluated": len(games),
        "unique_game_dates": len(dates),
        "candidate_scope_warning": source.get("candidate_scope"),
        "folds": folds,
        "pooled_oof": pooled,
        "interpretation": (
            "Audit exploratoire uniquement : les candidats proviennent des "
            "boxscores finaux. Ne pas déployer ces calibrateurs en production "
            "avant correction du biais de composition et validation sur une "
            "période indépendante."
        ),
    }
    import os
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in result.items() if k != "folds"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
