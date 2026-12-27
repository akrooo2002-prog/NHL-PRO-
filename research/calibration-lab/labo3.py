#!/usr/bin/env python3
"""Labo 3 : le temps de jeu et le powerplay améliorent-ils le modèle joueurs en ligne ?
Apprentissage 2024-25 + 2025-26, jugement sur 2026-27."""
import argparse
import json
import os
from collections import defaultdict

import labo
import labo2
import engine


def en_minutes(t):
    m, _, s = str(t or "0:00").partition(":")
    return int(m) + int(s or 0) / 60


def superiorite(code, camp):
    """Le camp ('h' ou 'a') joue-t-il en supériorité numérique (hors gardien sorti) ?"""
    if not code or len(code) != 4:
        return False
    ga, sa, sh, gh = (int(c) for c in code)
    ext, dom = sa - (ga == 0), sh - (gh == 0)
    return dom > ext if camp == "h" else ext > dom


def ajouter_glace(g, pbp, boite):
    """Complète chaque joueur : [..., minutes, buts en supériorité, points en supériorité]."""
    for v in g["joueurs"].values():
        v.extend([0.0, 0, 0])
    stats = boite.get("playerByGameStats", {})
    for camp in ("awayTeam", "homeTeam"):
        for groupe in ("forwards", "defense"):
            for p in stats.get(camp, {}).get(groupe, []):
                v = g["joueurs"].get(str(p.get("playerId")))
                if v:
                    v[5] = en_minutes(p.get("toi"))
    for e in pbp["plays"]:
        if e.get("typeDescKey") != "goal" or (e.get("periodDescriptor") or {}).get("periodType") == "SO":
            continue
        d = e.get("details") or {}
        buteur = g["joueurs"].get(str(d.get("scoringPlayerId")))
        if not buteur or not superiorite(e.get("situationCode"), buteur[0]):
            continue
        buteur[6] += 1
        for k in ("scoringPlayerId", "assist1PlayerId", "assist2PlayerId"):
            v = g["joueurs"].get(str(d.get(k)))
            if v:
                v[7] += 1
    return g


def lire(g):
    pbp = labo.get(f"{labo.API}/gamecenter/{g['id']}/play-by-play")
    boite = labo.get(f"{labo.API}/gamecenter/{g['id']}/boxscore")
    if not pbp or not pbp.get("plays") or not boite:
        return None
    g = labo2._lire(g, pbp)
    g["joueurs"] = labo2.joueurs_du_match(pbp)
    return ajouter_glace(g, pbp, boite)


def lignes(jeux, feats):
    """Lignes du labo 2, enrichies des variables de glace connues avant le match."""
    base = labo2.lignes_joueurs(
        [dict(g, joueurs={k: v[:5] for k, v in g["joueurs"].items()}) for g in jeux], feats)
    tot = defaultdict(lambda: [0, 0.0, 0])
    der = defaultdict(list)
    glace = {}
    for g in jeux:
        s = g["season"]
        for pid, v in g["joueurs"].items():
            dix = der[(s, pid)][-10:]
            glace[(g["id"], pid)] = engine.traits_glace(
                tot[(s, pid)], tot.get((s - 10001, pid), (0, 0.0, 0)),
                (len(dix), sum(x[0] for x in dix), sum(x[1] for x in dix)), v[1])
        for pid, v in g["joueurs"].items():
            t = tot[(s, pid)]
            t[0] += 1
            t[1] += v[5]
            t[2] += v[6]
            der[(s, pid)].append((v[5], v[7]))
    return [dict(l, x2=l["x"] + glace[(l["gid"], l["pid"])]) for l in base]


def comparer(lst, histo, rapport, params):
    app = [l for l in lst if l["s"] in labo2.APPRIS]
    epr = [l for l in lst if l["s"] == labo.EPREUVE]
    rapport.append(f"# Labo 3 : temps de jeu et powerplay\n\nAppris sur {len(app)} performances, "
                   f"jugé sur {len(epr)} de 2026-27.\n\n| Marché | Modèle en ligne | Avec temps de jeu "
                   "| IC 95 % | Verdict |\n|---|---|---|---|---|")
    params["joueurs"], params["verdicts"] = {}, {}
    avant = {}
    for mk, (cle, k) in labo2.MARCHES.items():
        Y = [int(l[cle] >= k) for l in app]
        w1 = engine.MODELE_JOUEUR[mk]
        w2 = labo2.logistique([l["x2"] for l in app], Y)
        ecarts, a, b = defaultdict(list), [], []
        for l in epr:
            y = int(l[cle] >= k)
            a.append(labo.perte(labo2.proba(w1, l["x"]), y))
            b.append(labo.perte(labo2.proba(w2, l["x2"]), y))
            ecarts[l["date"]].append(b[-1] - a[-1])
        mot, ic = labo2.verdict(ecarts)
        rapport.append(f"| {mk} | {sum(a) / len(a):.5f} | {sum(b) / len(b):.5f} | "
                       f"{f'{ic[0]:+.5f} à {ic[1]:+.5f}' if ic else '—'} | {mot} |")
        params["joueurs"][mk] = [round(v, 5) for v in w2]
        params["verdicts"][mk] = mot
        avant[mk] = w1

    rapport.append("\n## Les 5 meilleurs choix de chaque journée 2026-27\n\n| Marché | Avant : annoncé "
                   "/ réel | Après : annoncé / réel |\n|---|---|---|")
    jours = defaultdict(list)
    for l in epr:
        jours[l["date"]].append(l)
    for mk in ("buteur", "passeur", "pointeur"):
        cle, k = labo2.MARCHES[mk]
        cel = []
        for w, champ in ((avant[mk], "x"), (params["joueurs"][mk], "x2")):
            v = []
            for liste in jours.values():
                top = sorted(liste, key=lambda l: -labo2.proba(w, l[champ]))[:5]
                v += [(labo2.proba(w, l[champ]), int(l[cle] >= k)) for l in top]
            cel.append(f"{100 * sum(p for p, _ in v) / len(v):.1f} % / "
                       f"{100 * sum(y for _, y in v) / len(v):.1f} %")
        rapport.append(f"| {mk} | {cel[0]} | {cel[1]} |")

    # mêmes paris réels, ancien et nouveau modèle
    index = {(l["gid"], l["pid"]): l for l in epr}
    picks = histo.get("picks", {})
    ecarts, a, b = defaultdict(list), [], []
    for p in (picks.values() if isinstance(picks, dict) else picks):
        mk = labo2.ARCHIVE.get(p["mk"], p["mk"])
        m = str(p.get("k", "")).split(":")
        if mk in labo2.MARCHES and p.get("res") in ("g", "p") and len(m) == 3 and p.get("archive"):
            l = index.get((p["gid"], m[2]))
            if l:
                cle, k = labo2.MARCHES[mk]
                y = int(l[cle] >= k)
                a.append(labo.perte(labo2.proba(avant[mk], l["x"]), y))
                b.append(labo.perte(labo2.proba(params["joueurs"][mk], l["x2"]), y))
                ecarts[p["date"]].append(b[-1] - a[-1])
    if a:
        mot, ic = labo2.verdict(ecarts)
        rapport.append(f"\nSur {len(a)} paris réels : {sum(a) / len(a):.5f} → {sum(b) / len(b):.5f} "
                       f"(IC 95 % {ic[0]:+.5f} à {ic[1]:+.5f}) : {mot}." if ic else "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--historique", default="data/historique.json")
    ap.add_argument("--sortie", default="data/labo")
    args = ap.parse_args()
    os.makedirs(args.sortie, exist_ok=True)
    with open(args.historique, encoding="utf-8") as fh:
        histo = json.load(fh)
    labo.lire_match = lire
    jeux = labo.collecter()
    sans = sum(1 for g in jeux for v in g["joueurs"].values() if not v[5])
    total = sum(len(g["joueurs"]) for g in jeux)
    print(f"contrôle temps de jeu : {sans} fiches sans minutes sur {total}", flush=True)
    if sans > .03 * total:
        raise SystemExit("Temps de jeu trop souvent absent, arrêt.")
    rapport, params = [], {}
    comparer(lignes(jeux, labo.caracteristiques(jeux)), histo, rapport, params)
    texte = "\n".join(rapport) + "\n"
    print(texte)
    with open(os.path.join(args.sortie, "rapport.md"), "w", encoding="utf-8") as fh:
        fh.write(texte)
    print("PARAMS " + json.dumps(params, separators=(",", ":")))


if __name__ == "__main__":
    main()
