"""Regression tests for Winamax player-market normalization."""
from winamax_nhl import _target_of, _rows_from_catalog

CASES = {
    "Buteur": "Buteur",
    "Passes décisives du joueur : 1 ou plus": "1 passe ou plus",
    "Passe décisive du joueur : 1 ou plus": "1 passe ou plus",
    "Passes du joueur : 1+": "1 passe ou plus",
    "Passes décisives du joueur : 2 ou plus": "2 passes ou plus",
    "3 passes ou plus": "3 passes ou plus",
    "Points du joueur : 1 ou plus": "1 point ou plus",
    "Point du joueur : 1+": "1 point ou plus",
    "2 points ou plus": "2 points ou plus",
    "Points du joueur : 3 ou plus": "3 points ou plus",
}

for title, expected in CASES.items():
    actual = _target_of(title)
    assert actual == expected, f"{title!r}: attendu {expected!r}, reçu {actual!r}"

print(f"Winamax market normalization: {len(CASES)}/{len(CASES)} tests passed")

# Regression: Winamax may serialize marketId as a string. The six NHL
# player-prop thresholds must still be recognized and retain their real odds.
bets, outcomes, odds = {}, {}, {}
for i, (market_id, label, tier) in enumerate([
    ("9267", "Passes décisives du joueur : 1 ou plus", 1),
    ("9267", "Passes décisives du joueur : 2 ou plus", 2),
    ("9267", "Passes décisives du joueur : 3 ou plus", 3),
    ("969", "Points du joueur : 1 ou plus", 1),
    ("969", "Points du joueur : 2 ou plus", 2),
    ("969", "Points du joueur : 3 ou plus", 3),
], 1):
    oid = str(1000 + i)
    bets[str(i)] = {
        "matchId": "72910104", "betId": i, "betTypeName": label,
        "marketId": market_id, "specialBetValue": f"total={tier}",
        "betTypeCategory": "Stats joueurs", "outcomes": [oid],
    }
    outcomes[oid] = {"label": f"Joueur {i}", "playerId": i}
    odds[oid] = 1.75
rows = _rows_from_catalog("72910104", {
    "bets": bets, "outcomes": outcomes, "odds": odds,
    "matches": {"72910104": {"title": "Match test", "matchStart": 1}},
})
assert len(rows) == 6, f"attendu 6 props, reçu {len(rows)}"
assert sum(r["target"] == "1 passe ou plus" for r in rows) == 1
assert sum(r["target"] == "1 point ou plus" for r in rows) == 1
assert all(r["odds"] == 1.75 for r in rows)
print("Winamax player market IDs/string regression: 6/6 tests passed")
