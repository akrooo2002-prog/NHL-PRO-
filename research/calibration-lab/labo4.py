#!/usr/bin/env python3
"""Labo 4 : la forme du moment améliore-t-elle le modèle joueurs en ligne ?
Apprentissage 2024-25 + 2025-26, jugement sur 2026-27 (jamais vu)."""
import argparse
import json
import math
import os
import time
from collections import defaultdict

import labo
import labo2
import labo3
import engine

MARCHES = ("buteur", "passeur", "pointeur", "doublePointeur")
LIGUE = (0.15, 0.26, 1.55)


def jour(d):
    return time.mktime(time.strptime(d, "%Y-%m-%d")) / 86400


def forme(hist, saison_tot):
    """Variables de forme connues AVANT le match.
    hist : [(buts, passes, tirs, minutes, date)] de la saison ; saison_tot : (gp, g, a, tirs)."""
    gp, g, a, t = saison_tot
    base = [(v + 15 * m) / (gp + 15) for v, m in zip((g, a, t), LIGUE)]
    taux = (base[0] + base[1], base[2])
    courte = []
    for n in (3, 5, 20):
        d = hist[-n:]
        pts = (sum(x[0] + x[1] for x in d) + 4 * taux[0]) / (len(d) + 4)
        tirs = (sum(x[2] for x in d) + 4 * taux[1]) / (len(d) + 4)
        courte += [math.log(pts + .05) - math.log(taux[0] + .05),
                   math.log(tirs + .2) - math.log(taux[1] + .2)]
    serie = disette = 0
    for x in reversed(hist):
        if x[0] + x[1] == 0:
            break
        serie += 1
    for x in reversed(hist):
        if x[0] + x[1]:
            break
        disette += 1
    series = [min(serie, 8) / 8, min(disette, 12) / 12]
    m3, m10 = hist[-3:], hist[-10:]
    glace = 0.0
    if m10:
        court = sum(x[3] for x in m3) / len(m3)
        long_ = sum(x[3] for x in m10) / len(m10)
        glace = math.log(max(1.0, court) / max(1.0, long_))
    return courte, series, [glace]


def lignes(jeux, feats):
    base = labo3.lignes(jeux, feats)
    hist, tot = defaultdict(list), defaultdict(lambda: [0, 0, 0, 0])
    equipe = defaultdict(list)                     # (saison, club) -> (pour, contre)
    extra = {}
    for g in jeux:
        s = g["season"]
        clubs = {"h": g["home"], "a": g["away"]}
        forme_eq = {}
        for c, club in clubs.items():
            d = equipe[(s, club)]
            dix = d[-10:]
            forme_eq[c] = tuple((sum(x[i] for x in dix) + 5 * 3.05) / (len(dix) + 5) for i in (0, 1))
        for pid, v in g["joueurs"].items():
            h = hist[(s, pid)]
            courte, series, glace = forme(h, tot[(s, pid)])
            absent = 1.0 if h and jour(g["date"]) - jour(h[-1][4]) > 10 else 0.0
            moi, lui = v[0], "a" if v[0] == "h" else "h"
            equipes = [math.log(forme_eq[moi][0] / 3.05), math.log(forme_eq[lui][1] / 3.05)]
            extra[(g["id"], pid)] = {"forme": courte, "series": series, "glace": glace + [absent],
                                     "equipes": equipes}
        for pid, v in g["joueurs"].items():
            hist[(s, pid)].append((v[2], v[3], v[4], v[5], g["date"]))
            for i, x in enumerate((1, v[2], v[3], v[4])):
                tot[(s, pid)][i] += x
        pour = {c: g["buts"].count(c) for c in "ha"}
        for c, club in clubs.items():
            equipe[(s, club)].append((pour[c], pour["a" if c == "h" else "h"]))
    for l in base:
        l["extra"] = extra[(l["gid"], l["pid"])]
    return base


GROUPES = {
    "forme 3/5/20 matchs": ("forme",),
    "séries et disettes": ("series",),
    "temps de jeu récent et retour": ("glace",),
    "forme des équipes": ("equipes",),
    "tout ensemble": ("forme", "series", "glace", "equipes"),
}


def variables(l, parts):
    return l["x2"] + [v for p in parts for v in l["extra"][p]]


def comparer(lst, rapport, params):
    app = [l for l in lst if l["s"] in labo2.APPRIS]
    epr = [l for l in lst if l["s"] == labo.EPREUVE]
    jours = defaultdict(list)
    for l in epr:
        jours[l["date"]].append(l)
    rapport.append(f"# Labo 4 : la forme du moment\n\nAppris sur {len(app)} performances, jugé sur "
                   f"{len(epr)} de 2026-27.\n\n| Marché | Ajout | Perte en ligne | Perte avec ajout "
                   "| IC 95 % | Verdict | Top 5 du jour avant → après |\n|---|---|---|---|---|---|---|")
    for mk in MARCHES:
        cle, k = labo2.MARCHES[mk]
        Y = [int(l[cle] >= k) for l in app]
        w1 = engine.MODELE_JOUEUR[mk]

        def top5(proba):
            v = [int(l[cle] >= k) for liste in jours.values()
                 for l in sorted(liste, key=lambda l: -proba(l))[:5]]
            return 100 * sum(v) / len(v)

        avant = top5(lambda l: labo2.proba(w1, l["x2"]))
        for nom, parts in GROUPES.items():
            w2 = labo2.logistique([variables(l, parts) for l in app], Y, ridge=3.0, iterations=12)
            ecarts, a, b = defaultdict(list), 0.0, 0.0
            for l in epr:
                y = int(l[cle] >= k)
                x = labo.perte(labo2.proba(w1, l["x2"]), y)
                z = labo.perte(labo2.proba(w2, variables(l, parts)), y)
                a, b = a + x, b + z
                ecarts[l["date"]].append(z - x)
            mot, ic = labo2.verdict(ecarts)
            apres = top5(lambda l: labo2.proba(w2, variables(l, parts)))
            ligne = (f"| {mk} | {nom} | {a / len(epr):.5f} | {b / len(epr):.5f} | "
                     f"{f'{ic[0]:+.5f} à {ic[1]:+.5f}' if ic else '—'} | {mot} | "
                     f"{avant:.1f} % → {apres:.1f} % |")
            rapport.append(ligne)
            print(ligne, flush=True)
            params.setdefault(mk, {})[nom] = [round(v, 5) for v in w2]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sortie", default="data/labo")
    args = ap.parse_args()
    os.makedirs(args.sortie, exist_ok=True)
    labo.lire_match = labo3.lire
    jeux = labo.collecter()
    rapport, params = [], {}
    comparer(lignes(jeux, labo.caracteristiques(jeux)), rapport, params)
    texte = "\n".join(rapport) + "\n"
    print(texte)
    with open(os.path.join(args.sortie, "rapport.md"), "w", encoding="utf-8") as fh:
        fh.write(texte)
    print("PARAMS " + json.dumps(params, separators=(",", ":")))


if __name__ == "__main__":
    main()
