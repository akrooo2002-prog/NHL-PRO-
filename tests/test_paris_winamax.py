#!/usr/bin/env python3
"""Tests hors-ligne des prix Winamax associés aux joueurs et combinés."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from datetime import datetime, timezone
from paris import _cote_totale, _cote_winamax_jambe, combines, propositions, tickets_jackpot


def test_combines_require_every_exact_price():
    now = datetime(2026, 12, 30, 18, 0, tzinfo=timezone.utc)
    games = []
    for gid, odd in ((1, 2.0), (2, 2.5), (3, 1.0)):
        player = {"id": gid, "name": f"Player {gid}", "abbr": "MTL", "flags": [],
                  "pointeur": {"rank": 1, "prob": 0.6, "palier": 2},
                  "winamaxOdds": [{"target": "1 point ou plus", "odds": odd, "available": True}]}
        games.append({"id": gid, "date": "2026-12-30", "startUtc": "2026-12-30T20:00:00Z",
                      "home": "MTL", "away": "BOS", "players": [player], "combos": {},
                      "match": {"ml": {"home": 0.5, "away": 0.5},
                                "wmx": {"home": 0.5, "away": 0.5},
                                "total": {"plus55": 0.5, "barres": 6.0}}})
    tickets = combines({"games": games}, now)
    assert len(tickets) == 1
    assert tickets[0]["oddsComplete"] is True
    assert tickets[0]["coteWinamax"] == 5.0
    assert all(leg["winamaxOdd"] > 1 for leg in tickets[0]["legs"])
    assert len(tickets[0]["legs"]) == 2
    print("[OK] le combiné écarte la jambe à cote invalide et ne totalise que les prix exacts")



def test_cote_totale():
    assert _cote_totale([{"winamaxOdd": 2.0}, {"winamaxOdd": 1.5}]) == 3.0
    assert _cote_totale([{"winamaxOdd": 2.0}, {"winamaxOdd": None}]) is None
    assert _cote_totale([{"winamaxOdd": 1.0}]) is None
    print("[OK] cote totale = produit exact, aucune cote manquante toleree")


def test_seuils_distincts():
    odds = [
        {"target": "1 point ou plus", "odds": 1.55, "available": True},
        {"target": "2 points ou plus", "odds": 3.2, "available": True},
        {"target": "3 points ou plus", "odds": 8.0, "available": True},
        {"target": "1 passe ou plus", "odds": 1.9, "available": True},
        {"target": "2 passes ou plus", "odds": 4.5, "available": True},
        {"target": "3 passes ou plus", "odds": 12.0, "available": True},
    ]
    p = {"id": 7, "name": "Nick Suzuki", "abbr": "MTL", "flags": [], "winamaxOdds": odds}
    for mk in ("buteur", "passeur", "pointeur", "doubleButeur", "tripleButeur",
               "doublePointeur", "triplePointeur"):
        p[mk] = {"rank": 1, "prob": 0.4, "palier": 2}
    g = {"id": 99, "date": "2026-12-30", "startUtc": "2026-12-30T20:00:00Z",
         "home": "MTL", "away": "BOS", "players": [p], "combos": {}, "match": None}
    rows = {x["mk"]: x for x in propositions(g)}
    assert [x["target"] for x in rows["pointeur"]["winamaxOdds"]] == ["1 point ou plus"]
    assert [x["target"] for x in rows["doublePointeur"]["winamaxOdds"]] == ["2 points ou plus"]
    assert [x["target"] for x in rows["triplePointeur"]["winamaxOdds"]] == ["3 points ou plus"]
    assert [x["target"] for x in rows["passeur"]["winamaxOdds"]] == ["1 passe ou plus"]
    assert rows["pointeur"]["winamaxOdd"] == 1.55
    print("[OK] 1+, 2+ et 3+ points/passes restent des marchés distincts")


def test_full_player_identity_for_combo():
    g = {"players": [
        {"id": 1, "name": "Alex Tuch"},
        {"id": 2, "name": "Brady Tkachuk"},
        {"id": 3, "name": "Matthew Tkachuk"},
    ], "winamaxMarkets": [
        {"target": "Double chance buteur", "player": "A. Tuch ou B. Tkachuk", "odds": 2.25, "available": True},
        {"target": "Double chance buteur", "player": "A. Tuch ou M. Tkachuk", "odds": 2.4, "available": True},
    ]}
    row = _cote_winamax_jambe(g, "multi", g["players"][:2])
    assert row and row["odds"] == 2.25
    assert _cote_winamax_jambe(g, "multi", [g["players"][0], g["players"][2]])["odds"] == 2.4
    print("[OK] noms abrégés résolus sur prénom/initiale + nom, sans confondre les homonymes")


def test_jackpot_without_all_prices_is_hidden():
    g = {"id": 1, "date": "2026-12-30", "startUtc": "2026-12-30T20:00:00Z",
         "home": "MTL", "away": "BOS", "jackpots": [
             {"code": "bad", "titre": "Incomplet", "note": "", "prob": .2,
              "legs": [{"pids": [1], "oddsVerified": True, "winamaxOdd": 2.0},
                       {"pids": [2], "oddsVerified": False, "winamaxOdd": None}]},
             {"code": "ok", "titre": "Complet", "note": "", "prob": .2,
              "legs": [{"pids": [1], "oddsVerified": True, "winamaxOdd": 2.0, "winamaxOdds": [{"odds": 2.0}]},
                       {"pids": [2], "oddsVerified": True, "winamaxOdd": 3.0, "winamaxOdds": [{"odds": 3.0}]}]},
         ]}
    tickets = tickets_jackpot(g)
    assert len(tickets) == 1 and tickets[0]["code"] == "ok"
    assert tickets[0]["coteWinamax"] == 6.0 and tickets[0]["oddsComplete"] is True
    print("[OK] les combinés incomplets sont écartés, les cotes complètes sont multipliées")



def test_duplicate_prices_are_not_verified():
    p = {"id": 8, "name": "Nick Suzuki", "abbr": "MTL", "flags": [],
         "winamaxOdds": [
             {"target": "1 point ou plus", "odds": 1.55, "available": True},
             {"target": "1 point ou plus", "odds": 1.62, "available": True},
         ]}
    p["pointeur"] = {"rank": 1, "prob": 0.4, "palier": 1}
    g = {"id": 100, "date": "2026-12-30", "startUtc": "2026-12-30T20:00:00Z",
         "home": "MTL", "away": "BOS", "players": [p], "combos": {}, "match": None}
    pick = next(x for x in propositions(g) if x["mk"] == "pointeur")
    assert pick["oddsVerified"] is False
    assert pick["winamaxOdd"] is None
    assert len(pick["winamaxOdds"]) == 2
    print("[OK] deux prix concurrents ne sont pas utilisés comme cote exacte")

if __name__ == "__main__":
    test_cote_totale()
    test_seuils_distincts()
    test_full_player_identity_for_combo()
    test_jackpot_without_all_prices_is_hidden()
    test_duplicate_prices_are_not_verified()
    test_combines_require_every_exact_price()
    print("6/6 tests Winamax prix joueurs/combinés OK")
