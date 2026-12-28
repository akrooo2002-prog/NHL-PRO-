#!/usr/bin/env python3
"""Tests de la mémoire des paris et du modèle de match (sans réseau)."""
from datetime import datetime, timedelta, timezone
import engine, paris

m = engine.modele_match(3.0, 3.0)
assert abs(m["ml"]["home"] + m["ml"]["away"] - 1) < 1e-3
assert abs(m["ml"]["home"] - .5) < 1e-3
assert abs(sum(m["reg"].values()) - 1) < 1e-3
assert m["wmx"]["home"] > m["reg"]["home"], "la garantie ne peut qu'ajouter des chances"
assert engine.modele_match(2.0, 2.0)["total"]["barres"] == 1
assert engine.modele_match(4.0, 4.0)["total"]["barres"] == 4

now = datetime.now(timezone.utc)
FEUILLE = {"joueurs": {1: {"g": 1, "a": 0, "p": 1}, 2: {"g": 0, "a": 2, "p": 2}},
           "score": {"away": 4, "home": 5}, "prolong": True, "mene": {"away": 3, "home": 1}}
v = lambda **p: paris.verdict(p, FEUILLE)
assert v(mk="buteur", pid=1) == "g" and v(mk="buteur", pid=2) == "p"
assert v(mk="buteur", pid=99) == "a", "joueur absent : pari annulé, pas perdu"
assert v(mk="doublePointeur", pid=2) == "g"
assert v(mk="ml", cote="home") == "g" and v(mk="ml", cote="away") == "p"
assert v(mk="wmx", cote="home") == "p", "victoire en prolongation : Résultat perdu"
assert v(mk="wmx", cote="away") == "g", "a mené de 3 : payé même en perdant"
assert v(mk="total", plus=True) == "g" and v(mk="total", plus=False) == "p"
assert v(mk="duo15", pids=[1, 2]) == "p" and v(mk="double", pids=[1, 2]) == "g"
assert paris.verdict({"mk": "buteur", "pid": 1}, {"annule": True}) == "a"

# feuille de match : lecture de la réponse NHL
def faux(url):
    if url.endswith("boxscore"):
        return {"gameState": "OFF", "awayTeam": {"score": 1}, "homeTeam": {"score": 4},
                "gameOutcome": {"lastPeriodType": "REG"},
                "playerByGameStats": {"homeTeam": {"forwards": [{"playerId": 1, "goals": 2, "assists": 0, "points": 2}]}}}
    return {"plays": [{"typeDescKey": "goal", "details": {"homeScore": h, "awayScore": 0},
                       "periodDescriptor": {"periodType": "REG"}} for h in (1, 2, 3)]}
f = paris.feuille(1, faux)
assert f["mene"]["home"] == 3 and f["joueurs"][1]["g"] == 2
assert paris.feuille(1, lambda u: {"gameState": "LIVE"}) is None

# une proposition est figée dès le coup d'envoi
def match(debut, prob):
    j = {"id": 1, "name": "A", "abbr": "AAA", "flags": [], "buteur": {"rank": 1, "prob": prob}}
    return {"games": [{"id": 9, "date": "2026-12-27", "startUtc": debut.isoformat(), "away": "AAA",
                       "home": "BBB", "players": [j], "preseason": False}]}
h, debut = {}, now + timedelta(hours=2)
paris.enregistrer(h, match(debut, .4), now)
paris.enregistrer(h, match(debut, .5), now)
assert h["picks"]["9:buteur:1"]["prob"] == .5, "modifiable avant le match"
paris.enregistrer(h, match(debut, .9), debut + timedelta(minutes=1))
assert h["picks"]["9:buteur:1"]["prob"] == .5, "figé après le coup d'envoi"
paris.regler(h, debut + timedelta(hours=4), faux)
assert h["picks"]["9:buteur:1"]["res"] == "g"
assert paris.bilan(h)["total"] == {"n": 1, "g": 1, "annonce": .5, "attente": 0, "annules": 0}
assert paris.bilan(h)["detail"] == {"2026-12-27": {"buteur": [1, 1, .5, 0]}}
assert h["picks"]["9:buteur:1"]["v"] == engine.VERSION_MODELE
assert paris.bilan(h)["suivi"] == {"buteur": [1, 1, .5, .25, 0]}
# un joueur absent n'annule que le MyMatch de son match, pas tout le combiné
def _feuille(url):
    if "play-by-play" in url:
        return {"plays": []}
    j = [{"playerId": 1, "goals": 1, "assists": 0, "points": 1}]
    return {"gameState": "OFF", "homeTeam": {"score": 3}, "awayTeam": {"score": 2},
            "playerByGameStats": {"homeTeam": {"forwards": j}, "awayTeam": {}}}


_leg = lambda gid, pid: {"gid": gid, "mk": "pointeur", "pids": [pid], "debut": "2026-01-01T00:00:00Z"}
_h = {"tickets": {
    "multi": {"type": "jackpot", "legs": [_leg(1, 1), _leg(2, 1), _leg(2, 99)]},
    "seul": {"type": "jackpot", "legs": [_leg(3, 1), _leg(3, 99)]}}}
paris.regler(_h, paris.quand("2026-01-02T00:00:00Z"), _feuille)
assert _h["tickets"]["multi"]["res"] == "g", _h["tickets"]["multi"]
assert _h["tickets"]["seul"]["res"] == "a"

print("test_paris : tout est OK")
