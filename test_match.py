"""Le site doit calculer exactement comme le labo."""
import os, random, sys, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "research", "calibration-lab"))
import engine
import labo

r = random.Random(3)
jeux, jour = [], datetime.date(2025, 10, 1)
for n in range(1, 1500):
    if n % 8 == 0:
        jour += datetime.timedelta(1)
    s = 20252026 if n <= 1312 else 20262027
    h, a = r.sample("BOS MTL TOR EDM COL NYR".split(), 2)
    jeux.append({"id": n, "date": jour.isoformat(), "season": s, "home": h, "away": a,
                 "hs": r.randint(0, 6), "as": r.randint(0, 6), "buts": "", "gardiens": {}})

p = dict(engine.LABO, gk=0, gkK=1000)
for i in (1400, 1497):
    g = jeux[i]
    # même journée exclue côté site : on compare à un labo privé des matchs du jour
    f = labo.caracteristiques([x for x in jeux if x["date"] < g["date"]] + [g])[-1]
    ici = engine.buts_attendus_labo(jeux, g["home"], g["away"], g["date"], g["season"],
                                    f["home"]["b2b"], f["away"]["b2b"])
    lh, la = labo.buts_attendus(f, p)
    assert abs(ici["home"] - lh) < 1e-9 and abs(ici["away"] - la) < 1e-9, (ici, lh, la)

assert engine.buts_attendus_labo([], "BOS", "MTL", "2026-10-01", 20262027) is None
m = engine.corriger_match(engine.modele_match(3.2, 2.7))
assert abs(m["ml"]["home"] + m["ml"]["away"] - 1) < 1e-6
assert m["total"]["plus65"] < m["total"]["plus55"] and m["total"]["barres"] in (1, 2, 3, 4)
# le simulateur des jackpots doit redonner les probabilités affichées : sinon
# un ticket de quinze sélections serait très surestimé
_m = {"lamHome": 3.2, "lamAway": 2.7, "reg": {"home": .46, "draw": .17, "away": .37},
      "ml": {"home": .55, "away": .45}}
_j = {1: {"cote": "home", "g": .45, "a": .55, "pt": .72}, 2: {"cote": "away", "g": .2, "a": .3, "pt": .42}}
_t = [[{"mk": mk, "pids": [i]}] for i in _j for mk in ("buteur", "pointeur")]
_r = engine.simuler_jackpots(_m, _j, _t, 7, n=200000)
for _obs, _att in zip(_r, (.45, .72, .2, .42)):
    assert abs(_obs - _att) < .007, (_obs, _att)

print("test_match : tout est OK")

# modèle joueurs : appliqué, cohérent entre marchés, et combinés calibrés
import json
import subprocess
racine = os.path.dirname(os.path.abspath(__file__))
if os.path.exists(os.path.join(racine, "data", "analyse.json")):
    with open(os.path.join(racine, "data", "analyse.json"), encoding="utf-8") as fh:
        a = json.load(fh)
    joueurs = [p for g in a["games"] if not g.get("preseason") for p in g["players"]]
    appris = [p for p in joueurs if p.get("modele")]
    if len(appris) <= .8 * len(joueurs):   # signalé sans bloquer la publication
        print(f"ATTENTION : modèle joueurs appliqué à {len(appris)} fiches sur {len(joueurs)}")
    for p in appris:
        v = {k: p[k]["prob"] for k in engine.MODELE_JOUEUR}
        assert v["tripleButeur"] <= v["doubleButeur"] <= v["buteur"] <= v["pointeur"], v
        assert v["triplePointeur"] <= v["doublePointeur"] <= v["pointeur"], v
    print(f"modèle joueurs : {len(appris)} fiches contrôlées, tout est OK")
    glace = [p["raw"]["toiMin"] for p in appris if p["raw"].get("toiMin")]
    print(f"temps de jeu : {len(glace)} fiches sur {len(appris)}, "
          f"moyenne {sum(glace) / max(1, len(glace)):.1f} min")
