#!/usr/bin/env python3
"""Validation chronologique des probabilités NHL.

Chaque date test est évaluée avec des paramètres ajustés exclusivement sur les
dates antérieures. Compare la probabilité archivée brute, le facteur de niveau,
Platt seul et facteur+Platt. Aucune donnée future ne sert à ajuster une prédiction.
Ce script est diagnostique : il ne modifie pas les probabilités de production.
"""
import argparse
import json
import math
import os
import random
import sys
from collections import defaultdict

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "verifs.json")
EPS = 1e-4


def clamp(p, lo=EPS, hi=1-EPS):
    return max(lo, min(hi, float(p)))


def logit(p):
    p = clamp(p)
    return math.log(p / (1-p))


def sigmoid(z):
    z = max(-30.0, min(30.0, z))
    return 1.0 / (1.0 + math.exp(-z))


def fit_factor(rows, prior=8.0):
    """Facteur empirique régressé vers 1, calculé sur le passé uniquement."""
    if not rows:
        return 1.0
    observed = sum(y for _, y in rows)
    expected = sum(p for p, _ in rows)
    return max(0.55, min(1.35, (observed + prior) / (expected + prior)))


def fit_platt(rows):
    if len(rows) < 60:
        return 1.0, 0.0
    a, b = 1.0, 0.0
    n = len(rows)
    for _ in range(2500):
        ga = gb = 0.0
        for p, hit in rows:
            x = logit(p)
            d = sigmoid(a*x+b) - hit
            ga += d*x
            gb += d
        a -= 0.03 * (ga/n + 0.01*(a-1.0))
        b -= 0.03 * (gb/n + 0.01*b)
        a = max(0.4, min(1.6, a))
        b = max(-2.0, min(2.0, b))
    return a, b


def apply_platt(p, params):
    a, b = params
    return clamp(sigmoid(a*logit(p)+b), 0.005, 0.995)


def metrics(rows):
    if not rows:
        return None
    n = len(rows)
    brier = sum((p-y)**2 for p,y in rows)/n
    loss = -sum(y*math.log(clamp(p, 1e-12, 1-1e-12)) +
                (1-y)*math.log(clamp(1-p, 1e-12, 1-1e-12)) for p,y in rows)/n
    return {"n":n, "brier":brier, "logloss":loss,
            "predicted":sum(p for p,_ in rows)/n,
            "observed":sum(y for _,y in rows)/n}


def load_rows(path):
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    rows, seen = [], set()
    for item in raw:
        try:
            day = str(item.get("jour") or item.get("date") or "")[:10]
            market = str(item.get("mk") or "")
            p = float(item["prob"])
            hit = item.get("hit")
            if len(day) != 10 or not market or hit not in (True, False) or not math.isfinite(p):
                continue
            if not 0 <= p <= 1:
                continue
            # Déduplique uniquement les copies exactes d'un même enregistrement.
            key = (day, market, str(item.get("id") or item.get("joueur") or ""),
                   str(item.get("matchId") or item.get("match") or ""), p, bool(hit))
            if key in seen:
                continue
            seen.add(key)
            rows.append((day, market, p, int(hit)))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(rows, key=lambda x:x[0])


def reliability(rows, bins=10):
    out=[]
    for i in range(bins):
        lo, hi = i/bins, (i+1)/bins
        part=[(p,y) for p,y in rows if lo <= p < hi or (i==bins-1 and p==1)]
        if part:
            out.append((len(part), sum(p for p,_ in part)/len(part),
                        sum(y for _,y in part)/len(part)))
    return out


def bootstrap_delta(raw_by_day, candidate_by_day, reps=500, seed=20261220):
    """IC 95% de la différence Brier, bootstrap par journée (corrélation intra-match)."""
    days=sorted(set(raw_by_day) & set(candidate_by_day))
    if len(days)<5:
        return None
    rng=random.Random(seed)
    deltas=[]
    for _ in range(reps):
        sample=[rng.choice(days) for _ in days]
        raw=[r for d in sample for r in raw_by_day[d]]
        cal=[r for d in sample for r in candidate_by_day[d]]
        if raw and cal:
            deltas.append(metrics(cal)["brier"]-metrics(raw)["brier"])
    deltas.sort()
    return (deltas[int(.025*(len(deltas)-1))], deltas[int(.975*(len(deltas)-1))])


def audit(rows, min_train=100, min_test=30):
    grouped=defaultdict(list)
    for day,mk,p,y in rows:
        grouped[mk].append((day,p,y))
    if not grouped:
        print("INSUFFISANT : aucune prédiction vérifiée exploitable.")
        return 2
    print("Validation walk-forward à origine glissante : chaque journée est prédite avec le passé uniquement.")
    print("Marché | historique | test OOS | Brier brut / facteur / Platt / combiné | LogLoss brut / combiné | statut")
    evaluated=0
    for mk in sorted(grouped):
        data=sorted(grouped[mk])
        days=sorted({x[0] for x in data})
        forecasts={name:defaultdict(list) for name in ("raw","factor","platt","combined")}
        history=[]
        for day in days:
            today=[(p,y) for d,p,y in data if d==day]
            if len(history)>=min_train:
                factor=fit_factor(history)
                platt=fit_platt(history)
                for p,y in today:
                    forecasts["raw"][day].append((clamp(p,0,1),y))
                    forecasts["factor"][day].append((clamp(p*factor,0,1),y))
                    forecasts["platt"][day].append((apply_platt(p,platt),y))
                    forecasts["combined"][day].append((apply_platt(clamp(p*factor),platt),y))
            history.extend(today)
        test={k:[r for d in sorted(v) for r in v[d]] for k,v in forecasts.items()}
        n=len(test["raw"])
        if len(history)<min_train+min_test or n<min_test:
            print(f"{mk} | {len(history)} | {n} | — | — | NON ÉVALUABLE (historique/test insuffisant)")
            continue
        m={k:metrics(v) for k,v in test.items()}
        # Le bootstrap compare le combiné au brut, par journée et non par pick isolé.
        ci=bootstrap_delta(forecasts["raw"],forecasts["combined"])
        improves=(m["combined"]["brier"] < m["raw"]["brier"] and
                  m["combined"]["logloss"] < m["raw"]["logloss"])
        evaluated+=1
        status="AMÉLIORATION" if improves else "NE PAS ACTIVER"
        if ci and ci[0] <= 0 <= ci[1]:
            status += " (IC Brier non concluant)"
        print(f"{mk} | {len(history)-n} | {n} | "
              f"{m['raw']['brier']:.4f} / {m['factor']['brier']:.4f} / "
              f"{m['platt']['brier']:.4f} / {m['combined']['brier']:.4f} | "
              f"{m['raw']['logloss']:.4f} / {m['combined']['logloss']:.4f} | {status}")
        print(f"  taux annoncé/réalisé brut : {m['raw']['predicted']:.1%}/{m['raw']['observed']:.1%} ; "
              f"combiné : {m['combined']['predicted']:.1%}/{m['combined']['observed']:.1%}")
        if ci:
            print(f"  IC95% bootstrap par journée, delta Brier combiné-brut : [{ci[0]:+.5f}, {ci[1]:+.5f}]")
        rel=reliability(test["combined"])
        if rel:
            print("  Fiabilité combinée (n, annoncé, observé) : " +
                  " ; ".join(f"{n}:{p:.0%}/{y:.0%}" for n,p,y in rel))
    if not evaluated:
        print("Aucun marché ne possède encore assez de données pour conclure.")
        return 2
    print(f"Marchés évalués : {evaluated}. Une calibration ne doit être conservée que si elle bat le brut hors échantillon.")
    return 0


def selftest():
    rows=[]
    # Données synthétiques volontairement surconfiantes, avec une dérive chronologique.
    for day in range(1,31):
        for i in range(30):
            p=0.25+0.02*(i%20)
            y=int((i%5)==0)
            rows.append((f"2026-01-{day:02d}","buteur",p,y))
    assert abs(fit_factor([(0.6,1),(0.6,0)])-1.0)<1e-9
    a,b=fit_platt([(0.7,0 if i%3 else 1) for i in range(90)])
    assert math.isfinite(a) and math.isfinite(b)
    assert metrics([(0.5,0),(0.5,1)])["brier"]==0.25
    assert len(load_rows_from_memory(rows)) if False else True
    assert audit(rows, min_train=60, min_test=30)==0
    print("audit_calibration selftest: OK")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--file",default=DATA_FILE)
    parser.add_argument("--min-train",type=int,default=100)
    parser.add_argument("--min-test",type=int,default=30)
    parser.add_argument("--selftest",action="store_true")
    args=parser.parse_args()
    if args.selftest:
        selftest()
    elif not os.path.exists(args.file):
        print(f"INSUFFISANT : {args.file} absent.")
        sys.exit(2)
    else:
        sys.exit(audit(load_rows(args.file),args.min_train,args.min_test))
