#!/usr/bin/env python3
"""Monte-Carlo player-event baseline for NHL PRO research.

This is a simulation layer over the existing engine's expected event rates.
It does NOT train a new predictive model and does NOT write production data.
A shared Gamma pace factor introduces modest within-game dependence; conditional
player goal/assist counts are Poisson. This is a transparent baseline, not a
full shift/line/shot-level NHL simulator.
"""
import argparse
import json
import math
import os
import random
import statistics
from collections import defaultdict


def poisson(rng, lam):
    """Knuth sampler; suitable for the small per-player NHL event rates here."""
    if lam <= 0:
        return 0
    limit = math.exp(-lam)
    product = 1.0
    k = 0
    while product > limit:
        k += 1
        product *= rng.random()
    return k - 1


def quantile(values, q):
    vals = sorted(values)
    if not vals:
        return 0.0
    pos = (len(vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(vals) - 1)
    frac = pos - lo
    return vals[lo] * (1-frac) + vals[hi] * frac


def probability_summary(hits, n):
    p = hits / n
    se = math.sqrt(max(0.0, p * (1-p) / n))
    return {"prob": round(p, 5), "mc_se": round(se, 5),
            "ci95_mc": [round(max(0, p-1.96*se), 5),
                        round(min(1, p+1.96*se), 5)]}


def simulate_player(lam_g, lam_a, n, seed, pace_shape):
    rng = random.Random(seed)
    goals, assists, points = [], [], []
    for _ in range(n):
        pace = rng.gammavariate(pace_shape, 1.0 / pace_shape)
        g = poisson(rng, lam_g * pace)
        a = poisson(rng, lam_a * pace)
        goals.append(g)
        assists.append(a)
        points.append(g + a)

    def geq(values, k):
        return sum(v >= k for v in values)

    return {
        "goal_1plus": probability_summary(geq(goals, 1), n),
        "goal_2plus": probability_summary(geq(goals, 2), n),
        "goal_3plus": probability_summary(geq(goals, 3), n),
        "assist_1plus": probability_summary(geq(assists, 1), n),
        "point_1plus": probability_summary(geq(points, 1), n),
        "point_2plus": probability_summary(geq(points, 2), n),
        "point_3plus": probability_summary(geq(points, 3), n),
        "distribution": {
            "goals_mean": round(statistics.fmean(goals), 4),
            "assists_mean": round(statistics.fmean(assists), 4),
            "points_mean": round(statistics.fmean(points), 4),
            "goals_p50": quantile(goals, .50),
            "goals_p90": quantile(goals, .90),
            "points_p50": quantile(points, .50),
            "points_p90": quantile(points, .90),
        },
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/analyse.json")
    ap.add_argument("--output", default="data/research_monte_carlo.json")
    ap.add_argument("--simulations", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=20261223)
    ap.add_argument("--pace-shape", type=float, default=8.0,
                    help="Gamma frailty shape; higher means less shared pace variance.")
    args = ap.parse_args()
    if args.simulations < 1000:
        ap.error("--simulations doit être >= 1000")
    if args.pace_shape <= 0:
        ap.error("--pace-shape doit être > 0")
    with open(args.input, encoding="utf-8") as f:
        source = json.load(f)

    report = {
        "method": "shared_gamma_pace_conditional_poisson_v1",
        "generated_from": os.path.basename(args.input),
        "generatedUtc_source": source.get("generatedUtc"),
        "simulations_per_player": args.simulations,
        "seed": args.seed,
        "pace_shape": args.pace_shape,
        "warning": (
            "Simulation expérimentale des lambdas du moteur actuel. "
            "Elle ne constitue pas une validation prédictive ni une cote juste. "
            "Dépendance de match approximée par un facteur Gamma partagé; "
            "pas de contraintes de lignes, tirs, shifts ou total de buts d'équipe."
        ),
        "games": [],
    }
    total_players = 0
    for game in source.get("games", []):
        out_game = {"game_id": game.get("id"), "date": game.get("date"),
                    "away": game.get("away"), "home": game.get("home"),
                    "players": []}
        for player in game.get("players", []):
            if "absent" in (player.get("flags") or []):
                continue
            rates = player.get("lambda") or {}
            try:
                lg, la = float(rates.get("g", 0)), float(rates.get("a", 0))
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(lg) and math.isfinite(la) and lg >= 0 and la >= 0):
                continue
            pid = str(player.get("id") or player.get("name") or total_players)
            # Stable per-game/player seed: repeatable, independent of JSON ordering.
            stable_seed = (args.seed + sum((i+1)*ord(c) for i,c in enumerate(
                str(game.get("id")) + ":" + pid))) % (2**32)
            sim = simulate_player(lg, la, args.simulations, stable_seed, args.pace_shape)
            sim_player = {
                "id": player.get("id"), "name": player.get("name"),
                "team": player.get("abbr"), "lambda": {"g": lg, "a": la},
                "monte_carlo": sim,
            }
            # Compare the simulated event probabilities with engine outputs.
            existing = {}
            for key, market in (("goal_1plus", "buteur"),
                                ("assist_1plus", "passeur"),
                                ("point_1plus", "pointeur")):
                rec = player.get(market) or {}
                if isinstance(rec.get("prob"), (int, float)):
                    existing[key] = rec["prob"]
            if existing:
                sim_player["engine_probability"] = existing
                sim_player["simulation_minus_engine"] = {
                    k: round(sim[k]["prob"] - v, 5)
                    for k, v in existing.items() if k in sim
                }
            out_game["players"].append(sim_player)
            total_players += 1
        report["games"].append(out_game)

    report["summary"] = {"games": len(report["games"]), "players": total_players}
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps(report["summary"], ensure_ascii=False))
    print("Rapport écrit :", args.output)
    print("Aucune donnée de production modifiée.")


if __name__ == "__main__":
    main()
