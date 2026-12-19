#!/usr/bin/env python3
"""Audit walk-forward des probabilités à partir des pronostics réellement archivés.

Le modèle de calibration est ajusté uniquement sur la partie ancienne (train),
puis évalué sur les dates ultérieures (test). Les marchés ne sont jamais mélangés.
Ce script est diagnostique : il ne modifie aucune probabilité de production.
"""
import argparse
import json
import math
import os
import sys
from collections import defaultdict

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "verifs.json")


def logit(p):
    p = max(1e-4, min(1 - 1e-4, float(p)))
    return math.log(p / (1 - p))


def sigmoid(z):
    z = max(-30.0, min(30.0, z))
    return 1.0 / (1.0 + math.exp(-z))


def fit_platt(rows):
    a, b = 1.0, 0.0
    n = len(rows)
    for _ in range(2500):
        ga = gb = 0.0
        for p, hit in rows:
            x = logit(p)
            d = sigmoid(a * x + b) - hit
            ga += d * x
            gb += d
        a -= 0.03 * ga / n
        b -= 0.03 * gb / n
        a = max(0.25, min(2.5, a))
        b = max(-3.0, min(3.0, b))
    return a, b


def metrics(rows):
    if not rows:
        return None
    n = len(rows)
    brier = sum((p - y) ** 2 for p, y in rows) / n
    eps = 1e-12
    loss = -sum(y * math.log(max(eps, p)) + (1-y) * math.log(max(eps, 1-p))
                for p, y in rows) / n
    observed = sum(y for _, y in rows) / n
    predicted = sum(p for p, _ in rows) / n
    return {"n": n, "brier": round(brier, 6), "logloss": round(loss, 6),
            "predicted_rate": round(predicted, 4), "observed_rate": round(observed, 4)}


def load_rows(path):
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    rows = []
    for item in raw:
        try:
            day = str(item.get("jour") or item.get("date") or "")
            market = str(item.get("mk") or "")
            p = float(item["prob"])
            hit = 1 if item.get("hit") is True else 0 if item.get("hit") is False else None
            if len(day) == 10 and market and hit is not None and math.isfinite(p):
                rows.append((day, market, max(0.0, min(1.0, p)), hit))
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def audit(rows, min_train, min_test):
    dates = sorted({r[0] for r in rows})
    if len(dates) < 3:
        print("INSUFFISANT : moins de 3 dates de résultats vérifiés.")
        return 0
    cut = max(1, min(len(dates)-1, int(len(dates) * 0.70)))
    train_dates, test_dates = set(dates[:cut]), set(dates[cut:])
    grouped = defaultdict(lambda: {"train": [], "test": []})
    for day, market, p, hit in rows:
        zone = "train" if day in train_dates else "test"
        grouped[market][zone].append((p, hit))

    print(f"Walk-forward : {len(train_dates)} dates train / {len(test_dates)} dates test")
    print("Marché | train | test | Brier brut → calibré | LogLoss brut → calibré | taux prévu / observé")
    eligible = 0
    for market in sorted(grouped):
        tr, te = grouped[market]["train"], grouped[market]["test"]
        if len(tr) < min_train or len(te) < min_test:
            print(f"{market} | {len(tr)} | {len(te)} | NON ÉVALUABLE (échantillon insuffisant)")
            continue
        a, b = fit_platt(tr)
        raw = metrics(te)
        calibrated = metrics([(sigmoid(a * logit(p) + b), y) for p, y in te])
        eligible += 1
        print(f"{market} | {len(tr)} | {len(te)} | "
              f"{raw['brier']:.5f} → {calibrated['brier']:.5f} | "
              f"{raw['logloss']:.5f} → {calibrated['logloss']:.5f} | "
              f"{raw['predicted_rate']:.1%}/{raw['observed_rate']:.1%}")
    if not eligible:
        print("Aucun marché ne possède encore assez de données pour conclure.")
    else:
        print(f"Marchés évalués indépendamment : {eligible}. "
              "Une calibration n'est utile que si elle améliore les métriques sur le test.")
    return 0


def selftest():
    rows = []
    for day in range(1, 11):
        for i in range(20):
            p = 0.25 + 0.02 * (i % 10)
            hit = (i % 4 == 0)
            rows.append((f"2026-01-{day:02d}", "buteur", p, int(hit)))
    cut = 7
    tr = [(p, y) for d, _, p, y in rows if int(d[-2:]) <= cut]
    te = [(p, y) for d, _, p, y in rows if int(d[-2:]) > cut]
    a, b = fit_platt(tr)
    assert len(tr) == 140 and len(te) == 60
    assert math.isfinite(a) and math.isfinite(b)
    assert metrics(te)["n"] == 60
    print("audit_calibration selftest: OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", default=DATA_FILE)
    parser.add_argument("--min-train", type=int, default=60)
    parser.add_argument("--min-test", type=int, default=30)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        selftest()
    elif not os.path.exists(args.file):
        print(f"INSUFFISANT : {args.file} absent.")
    else:
        sys.exit(audit(load_rows(args.file), args.min_train, args.min_test))
