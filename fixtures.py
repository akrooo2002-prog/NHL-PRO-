#!/usr/bin/env python3
"""Jeu de données FICTIF au format pronos.json, pour tester sans l'API NHL.
  python3 fixtures.py   -> écrit data/pronos.json puis lancer engine.py
Aucun nom ni chiffre n'est réel : ne jamais publier un site construit avec."""
import json, os, random, time
import engine

random.seed(7)
ROOT = os.path.dirname(os.path.abspath(__file__))
NOMS = {v: k for k, v in engine.FR2ABBR.items()}
now = time.time()
iso = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(s))
equipes = sorted(NOMS)[:12]
saisons = ["20252026", "20262027"]
rosters, skaters, goalies, teams, logs, starters = {}, {s: [] for s in saisons}, {s: [] for s in saisons}, {s: [] for s in saisons}, {}, {}
pid = 8470000
for t in equipes:
    ros = {"forwards": [], "defensemen": [], "goalies": []}
    force = random.uniform(.8, 1.2)
    for i in range(18):
        pid += 1
        grp = "forwards" if i < 12 else "defensemen"
        ros[grp].append({"id": pid, "firstName": {"default": "Test"}, "lastName": {"default": f"{t}{i}"},
                         "positionCode": "C" if grp == "forwards" else "D", "headshot": ""})
        for s in saisons:
            gp = 80 if s == saisons[0] else 36
            g = int(gp * max(.03, .55 - i * .035) * force)
            a = int(gp * max(.08, .8 - i * .045) * force)
            skaters[s].append({"playerId": pid, "skaterFullName": f"Test {t}{i}", "teamAbbrevs": t,
                               "gamesPlayed": gp, "goals": g, "assists": a, "points": g + a,
                               "shots": g * 8 + 20, "timeOnIcePerGame": 1200 - i * 25, "ppPoints": (g + a) // 4,
                               "ppGoals": g // 4, "evGoals": g - g // 4, "evPoints": g + a - (g + a) // 4,
                               "positionCode": "C"})
        logs[str(pid)] = [{"gameId": 1, "gameDate": "2026-12-20", "goals": int(random.random() < .3),
                           "assists": int(random.random() < .4), "points": 1, "shots": 3, "toi": "18:00",
                           "opponentAbbrev": equipes[0]} for _ in range(8)]
    for i in range(2):
        pid += 1
        ros["goalies"].append({"id": pid, "firstName": {"default": "Gardien"}, "lastName": {"default": f"{t}{i}"}})
        sv = random.uniform(.885, .922)
        for s in saisons:
            goalies[s].append({"playerId": pid, "goalieFullName": f"Gardien {t}{i}", "teamAbbrevs": t,
                               "savePct": sv, "goalsAgainstAverage": 2.9, "gamesPlayed": 40 - i * 15})
        if not i:
            starters[t] = [{"playerId": pid, "name": f"Gardien {t}0", "date": "2026-12-20"}]
    rosters[t] = ros
    for s in saisons:
        teams[s].append({"franchiseName": NOMS[t], "gamesPlayed": 80 if s == saisons[0] else 36,
                         "goalsForPerGame": 3.05 * force, "goalsAgainstPerGame": 3.05 / force,
                         "shotsAgainstPerGame": 29.0, "penaltyKillPct": 79.0, "powerPlayPct": 21.0})
games = []
for d in range(3):
    jour = time.strftime("%Y-%m-%d", time.gmtime(now + d * 86400))
    ordre = random.sample(equipes, len(equipes))
    for i in range(0, 12, 2):
        games.append({"id": 2026020000 + d * 100 + i, "date": jour, "season": 20262027, "gameType": 2,
                      "startUtc": iso(now + d * 86400 + 3 * 3600 + i * 600), "away": ordre[i],
                      "home": ordre[i + 1], "venue": "Aréna de test"})
import random as _r
_h = _r.Random(11)
resultats = [{"id": s * 10000 + n, "date": f"{s // 10000}-{10 + n % 3:02d}-{1 + n % 27:02d}", "season": s,
              "home": h, "away": a, "hs": _h.randint(0, 6), "as": _h.randint(0, 6)}
             for s in (20242025, 20252026, 20262027)
             for n, (h, a) in enumerate((_h.sample(list(rosters), 2) for _ in range(300)))
             if s != 20262027 or 10 + n % 3 < 12]

confirme = {str(games[0]["id"]): {"goalies": {"home": rosters[games[0]["home"]]["goalies"][0]["id"]}, "absents": []}}
os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
json.dump({"generatedUtc": iso(now), "refSeason": saisons[0], "currentSeason": saisons[1], "games": games,
           "teams": equipes, "teamIndex": {t: {"abbr": t, "nameFr": t, "nameEn": NOMS[t]} for t in equipes},
           "resultats": resultats, "rosters": rosters, "skaters": skaters, "goalies": goalies, "teamStats": teams, "gameLogs": logs,
           "recentStarters": starters, "bios": {}, "rookies": {}, "overrides": confirme},
          open(os.path.join(ROOT, "data", "pronos.json"), "w"))
print(len(games), "matchs fictifs")
