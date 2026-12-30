"""Regression tests for Winamax player-market normalization."""
from winamax_nhl import _target_of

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
