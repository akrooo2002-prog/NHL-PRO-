"""Lecture d'une réponse The Odds API : noms, moyenne des books, priorité à Winamax."""
import cotes

joueurs = [{"id": 1, "name": "Nick Suzuki"}, {"id": 2, "name": "Cole Caufield"},
           {"id": 3, "name": "Jack Hughes"}, {"id": 4, "name": "Luke Hughes"}]


def book(k, mk, *o):
    return {"key": k, "markets": [{"key": mk, "outcomes": list(o)}]}


def pt(nom, prix, nom_pari="Over", point=0.5):
    return {"name": nom_pari, "description": nom, "price": prix, "point": point}


r = cotes.resumer({"bookmakers": [
    book("pinnacle", "player_points", pt("N. Suzuki", 1.5), pt("Nick Suzuki", 2.4, "Under"),
         pt("Nick Suzuki", 3.0, point=1.5), pt("J. Hughes", 1.4), pt("Hughes", 9)),
    book("fanduel", "player_points", pt("Nick Suzuki", 1.7)),
    book("winamax_fr", "player_goal_scorer_anytime", {"name": "Yes", "description": "Cole Caufield", "price": 2.1}),
    book("fanduel", "player_goal_scorer_anytime", {"name": "Yes", "description": "Cole Caufield", "price": 2.5}),
]}, joueurs)
assert r["1"]["pointeur"] == {"cote": 1.6, "book": "marché", "n": 2}, r
assert r["2"]["buteur"] == {"cote": 2.1, "book": "winamax", "n": 1}, r
assert r["3"]["pointeur"]["cote"] == 1.4 and "4" not in r, r
assert cotes.abbr("Montréal Canadiens") == "MTL" and cotes.abbr("St Louis Blues") == "STL"
print("test_cotes : tout est OK")
