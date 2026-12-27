#!/usr/bin/env python3
"""Labo 2 : modèle joueurs rejoué match par match, et familles concurrentes pour
le vainqueur et le total de buts. Apprentissage 2024-25 + 2025-26, jugement sur
2026-27 (jamais vu), notamment contre les % réellement annoncés par le site."""
import argparse
import json
import math
import os
from collections import defaultdict

import labo
import engine

APPRIS = labo.SELECTION
MARCHES = {"buteur": ("g", 1), "passeur": ("a", 1), "pointeur": ("p", 1),
           "doubleButeur": ("g", 2), "doublePointeur": ("p", 2),
           "tripleButeur": ("g", 3), "triplePointeur": ("p", 3)}
ARCHIVE = {"outsiderButeur": "buteur", "outsiderPasseur": "passeur", "outsiderPointeur": "pointeur"}
_lire = labo.lire_match


def joueurs_du_match(pbp):
    """{pid: [côté, défenseur, buts, passes, tirs]} des patineurs en tenue."""
    dom = pbp["homeTeam"]["id"]
    out = {str(x["playerId"]): ["h" if x["teamId"] == dom else "a",
                                int(x.get("positionCode") == "D"), 0, 0, 0]
           for x in pbp.get("rosterSpots", []) if x.get("positionCode") != "G"}
    for e in pbp["plays"]:
        t, d = e.get("typeDescKey"), e.get("details") or {}
        if t not in ("goal", "shot-on-goal") or (e.get("periodDescriptor") or {}).get("periodType") == "SO":
            continue
        tireur = str(d.get("scoringPlayerId") if t == "goal" else d.get("shootingPlayerId"))
        if tireur in out:
            out[tireur][4] += 1
            out[tireur][2] += t == "goal"
        if t == "goal":
            for k in ("assist1PlayerId", "assist2PlayerId"):
                if str(d.get(k)) in out:
                    out[str(d.get(k))][3] += 1
    return out


def lire_complet(g):
    pbp = labo.get(f"{labo.API}/gamecenter/{g['id']}/play-by-play")
    if not pbp or not pbp.get("plays"):
        return None
    g = _lire(g, pbp)
    g["joueurs"] = joueurs_du_match(pbp)
    return g


def lignes_joueurs(jeux, feats):
    """Une ligne par patineur et par match : variables connues AVANT, puis résultat."""
    tot = defaultdict(lambda: [0, 0, 0, 0])          # (saison, pid) -> gp, g, a, tirs
    der = defaultdict(list)                          # (saison, pid) -> derniers matchs
    lignes = []
    for g, f in zip(jeux, feats):
        s = g["season"]
        if s in APPRIS or s == labo.EPREUVE:
            lh, la = labo.buts_attendus(f, dict(engine.LABO, gk=0, gkK=1000))
            sv = {}
            for cote, x in (("h", f["home"]), ("a", f["away"])):
                sv[cote] = (x["arrets"] + 900) / (x["tirs"] + 1000) if x["tirs"] else None
            for pid, (cote, d, but, passe, tirs) in g["joueurs"].items():
                moi, lui = ("home", "away") if cote == "h" else ("away", "home")
                dix = der[(s, pid)][-10:]
                x = engine.traits_joueur(
                    tot[(s, pid)], tot[(s - 10001, pid)] if (s - 10001, pid) in tot else (0, 0, 0, 0),
                    [len(dix)] + [sum(v[i] for v in dix) for i in range(3)],
                    lh if cote == "h" else la, cote == "h", d, sv["a" if cote == "h" else "h"],
                    f[moi]["b2b"], f[lui]["b2b"])
                lignes.append({"gid": g["id"], "cote": cote, "pid": pid, "s": s, "date": g["date"], "x": x,
                               "g": but, "a": passe, "p": but + passe})
        for pid, (_, _, but, passe, tirs) in g["joueurs"].items():
            for i, v in enumerate((1, but, passe, tirs)):
                tot[(s, pid)][i] += v
            der[(s, pid)].append((but, passe, tirs))
    return lignes


def resoudre(A, b):
    n = len(b)
    M = [row[:] + [v] for row, v in zip(A, b)]
    for i in range(n):
        piv = max(range(i, n), key=lambda r: abs(M[r][i]))
        M[i], M[piv] = M[piv], M[i]
        for r in range(i + 1, n):
            k = M[r][i] / M[i][i]
            for c in range(i, n + 1):
                M[r][c] -= k * M[i][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (M[i][n] - sum(M[i][c] * x[c] for c in range(i + 1, n))) / M[i][i]
    return x


def proba(w, x):
    z = max(-30.0, min(30.0, sum(a * b for a, b in zip(w, x))))
    return 1 / (1 + math.exp(-z))


def logistique(X, Y, ridge=1.0, iterations=30):
    """Régression logistique (Newton), pénalité légère hors constante."""
    n = len(X[0])
    w = [0.0] * n
    moy = min(1 - 1e-4, max(1e-4, sum(Y) / len(Y)))
    w[0] = math.log(moy / (1 - moy))
    for _ in range(iterations):
        grad = [0.0 if i == 0 else ridge * w[i] for i in range(n)]
        H = [[(ridge if i == j and i else 1e-9 if i == j else 0.0) for j in range(n)] for i in range(n)]
        for x, y in zip(X, Y):
            q = proba(w, x)
            e, v = q - y, q * (1 - q)
            for i in range(n):
                xi = x[i]
                if not xi:
                    continue
                grad[i] += e * xi
                vx, Hi = v * xi, H[i]
                for j in range(i, n):
                    Hi[j] += vx * x[j]
        for i in range(n):
            for j in range(i):
                H[i][j] = H[j][i]
        pas = resoudre(H, grad)
        w = [a - b for a, b in zip(w, pas)]
        if max(abs(p) for p in pas) < 1e-6:
            break
    return w


def verdict(ecarts):
    ic = labo.intervalle(ecarts)
    moy = sum(map(sum, ecarts.values())) / max(1, sum(map(len, ecarts.values())))
    mot = ("MIEUX, prouvé" if ic and ic[1] < 0 else "PIRE, prouvé" if ic and ic[0] > 0
           else "mieux sans preuve" if moy < 0 else "pas mieux")
    return mot, ic


def labo_joueurs(lignes, histo, rapport, params):
    app = [l for l in lignes if l["s"] in APPRIS]
    epr = [l for l in lignes if l["s"] == labo.EPREUVE]
    rapport.append(f"## Joueurs\n\nAppris sur {len(app)} performances (2024-26), "
                   f"jugé sur {len(epr)} performances de 2026-27.\n\n"
                   "| Marché | Hasard | Modèle | Annoncé moyen | Réel |\n|---|---|---|---|---|")
    params["joueurs"] = {}
    for mk, (cle, k) in MARCHES.items():
        Y = [int(l[cle] >= k) for l in app]
        w = logistique([l["x"] for l in app], Y)
        base = sum(Y) / len(Y)
        P = [proba(w, l["x"]) for l in epr]
        Ye = [int(l[cle] >= k) for l in epr]
        rapport.append(f"| {mk} | {sum(labo.perte(base, y) for y in Ye) / len(Ye):.4f} | "
                       f"{sum(labo.perte(p, y) for p, y in zip(P, Ye)) / len(Ye):.4f} | "
                       f"{100 * sum(P) / len(P):.2f} % | {100 * sum(Ye) / len(Ye):.2f} % |")
        params["joueurs"][mk] = [round(v, 5) for v in w]

    index = {(l["gid"], l["pid"]): l for l in epr}
    picks = histo.get("picks", {})
    par = defaultdict(list)
    for p in (picks.values() if isinstance(picks, dict) else picks):
        mk = ARCHIVE.get(p["mk"], p["mk"])
        morceaux = str(p.get("k", "")).split(":")
        if mk not in MARCHES or p.get("res") not in ("g", "p") or len(morceaux) != 3:
            continue
        l = index.get((p["gid"], morceaux[2]))
        if l:
            cle, k = MARCHES[mk]
            par[p["mk"]].append((p["date"], p["prob"], proba(params["joueurs"][mk], l["x"]),
                                 int(l[cle] >= k), int(p["res"] == "g")))
    rapport.append("\n### Sur les paris réellement proposés par le site\n\n"
                   "| Marché | Paris | Ancien annoncé | Nouveau annoncé | Réel | Perte ancienne | "
                   "Perte nouvelle | IC 95 % | Verdict |\n|---|---|---|---|---|---|---|---|---|")
    params["paris"] = {}
    groupes = dict(par)
    groupes["TOUS"] = [x for v in par.values() for x in v]
    for mk, v in sorted(groupes.items(), key=lambda t: -len(t[1])):
        if not v:
            continue
        ecarts = defaultdict(list)
        for d, a, n, y, _ in v:
            ecarts[d].append(labo.perte(n, y) - labo.perte(a, y))
        mot, ic = verdict(ecarts)
        m = len(v)
        rapport.append(
            f"| {mk} | {m} | {100 * sum(x[1] for x in v) / m:.1f} % | {100 * sum(x[2] for x in v) / m:.1f} % | "
            f"{100 * sum(x[3] for x in v) / m:.1f} % | {sum(labo.perte(x[1], x[3]) for x in v) / m:.4f} | "
            f"{sum(labo.perte(x[2], x[3]) for x in v) / m:.4f} | "
            f"{f'{ic[0]:+.4f} à {ic[1]:+.4f}' if ic else '—'} | {mot} |")
        params["paris"][mk] = {"n": m, "verdict": mot, "ic": ic}
    desaccords = sum(x[3] != x[4] for x in groupes["TOUS"])
    rapport.append(f"\nContrôle : résultat relu dans les feuilles de match différent de celui "
                   f"enregistré pour {desaccords} paris sur {len(groupes['TOUS'])}.")

    # le nouveau modèle classe-t-il mieux ? meilleurs choix de chaque journée
    jours = defaultdict(list)
    for l in epr:
        jours[l["date"]].append(l)
    rapport.append("\n### Les 5 meilleurs choix de chaque journée 2026-27 selon le modèle\n\n"
                   "| Marché | Annoncé | Réel | Paris |\n|---|---|---|---|")
    for mk in ("buteur", "passeur", "pointeur"):
        cle, k = MARCHES[mk]
        v = []
        for liste in jours.values():
            top = sorted(liste, key=lambda l: -proba(params["joueurs"][mk], l["x"]))[:5]
            v += [(proba(params["joueurs"][mk], l["x"]), int(l[cle] >= k)) for l in top]
        rapport.append(f"| {mk} | {100 * sum(p for p, _ in v) / len(v):.1f} % | "
                       f"{100 * sum(y for _, y in v) / len(v):.1f} % | {len(v)} |")


def labo_combos(lignes, rapport, params):
    """Duos et trios : la formule du site avec le nouveau modèle buteur, puis sa correction."""
    w = params["joueurs"]["buteur"]
    matchs = defaultdict(list)
    for l in lignes:
        matchs[l["gid"]].append((proba(w, l["x"]), l))
    jeux = {"double": (2, 1), "triple": (3, 1), "duo15": (2, 2), "trio15": (3, 2)}
    donnees = {mk: {"app": [], "epr": []} for mk in jeux}
    for liste in matchs.values():
        liste.sort(key=lambda t: -t[0])
        for cote in ("h", "a", None):
            sel = [t for t in liste if cote is None or t[1]["cote"] == cote]
            for mk, (n, k) in jeux.items():
                top = sel[:n]
                if len(top) < n:
                    continue
                if k == 1:
                    aucun = 1.0
                    for p, _ in top:
                        aucun *= 1 - p
                    q = (1 - aucun) * (0.95 if n == 2 else 0.88)
                else:
                    lam = sum(-math.log(1 - p) for p, _ in top) * 0.85
                    q = engine.poisson_geq(lam, k) * 0.75
                y = int(sum(l["g"] for _, l in top) >= k)
                quand = "epr" if top[0][1]["s"] == labo.EPREUVE else "app"
                donnees[mk][quand].append((q, y))
    rapport.append("\n## Duos et trios (2026-27)\n\n| Marché | Formule seule : annoncé | Corrigée : "
                   "annoncé | Réel | Perte seule | Perte corrigée |\n|---|---|---|---|---|---|")
    params["combos"] = {}
    for mk, v in donnees.items():
        a, b = labo.fit_platt(v["app"], ridge=1e-4)
        e = v["epr"]
        cor = [(labo.appliquer_platt(q, a, b), y) for q, y in e]
        rapport.append(
            f"| {mk} | {100 * sum(q for q, _ in e) / len(e):.1f} % | {100 * sum(q for q, _ in cor) / len(e):.1f} % | "
            f"{100 * sum(y for _, y in e) / len(e):.1f} % | {sum(labo.perte(q, y) for q, y in e) / len(e):.4f} | "
            f"{sum(labo.perte(q, y) for q, y in cor) / len(e):.4f} |")
        params["combos"][mk] = [round(a, 4), round(b, 4)]


def labo_familles(jeux, feats, rapport, params):
    """Le réglage actuel peut-il être battu en ajoutant Elo, tirs et gardiens ?"""
    elo = defaultdict(lambda: 1500.0)
    tirs = defaultdict(list)                          # (saison, équipe) -> (pour, contre)
    saison, lignes = None, []
    for g, f in zip(jeux, feats):
        if g["season"] != saison:
            saison = g["season"]
            for k in list(elo):
                elo[k] = 1500 + (elo[k] - 1500) * .65
        h, a = g["home"], g["away"]
        lh, la = labo.buts_attendus(f, dict(engine.LABO, gk=0, gkK=1000))
        m = engine.corriger_match(engine.modele_match(lh, la))
        part, volume, sv = [], [], []
        for t, x in ((h, f["home"]), (a, f["away"])):
            v = tirs[(saison, t)]
            p, c = sum(i for i, _ in v), sum(j for _, j in v)
            part.append((p + 300) / (p + c + 600))
            volume.append((p + c + 600) / (len(v) + 10) / 60)
            sv.append((x["arrets"] + 900) / (x["tirs"] + 1000) if x["tirs"] else .9)
        diff = (elo[h] + 40 - elo[a]) / 400
        commun = [diff, (part[0] - part[1]) * 10, (sv[0] - sv[1]) * 20,
                  int(f["home"]["b2b"]) - int(f["away"]["b2b"])]
        i = labo.issues(g)
        lignes.append({"s": saison, "date": g["date"], "lignes": {
            "ml": [(m["ml"]["home"], [1, labo.logit(m["ml"]["home"])] + commun, i["ml_h"])],
            "wmx": [(m["wmx"]["home"], [1, labo.logit(m["wmx"]["home"])] + commun, i["wmx_h"]),
                    (m["wmx"]["away"], [1, labo.logit(m["wmx"]["away"])] + [-v for v in commun], i["wmx_a"])],
            **{k: [(m["total"][n], [1, labo.logit(m["total"][n]), sum(volume) - 1,
                                    (sv[0] + sv[1] - 1.8) * 20,
                                    int(f["home"]["b2b"]) + int(f["away"]["b2b"])], i[k])]
               for k, n in (("o55", "plus55"), ("o65", "plus65"))}}})
        sh = sum(v["tirs"] for v in g["gardiens"].values() if v["cote"] == "a")
        sa = sum(v["tirs"] for v in g["gardiens"].values() if v["cote"] == "h")
        tirs[(saison, h)].append((sh, sa))
        tirs[(saison, a)].append((sa, sh))
        attendu = 1 / (1 + 10 ** (-diff))
        saut = 8 * math.log(abs(g["hs"] - g["as"]) + 1) * ((g["hs"] > g["as"]) - attendu)
        elo[h] += saut
        elo[a] -= saut

    rapport.append("\n## Vainqueur et buts : autre méthode (Elo, tirs, gardiens) contre le réglage actuel"
                   "\n\n| Sortie | Actuel | Enrichi | IC 95 % | Verdict |\n|---|---|---|---|---|")
    params["familles"] = {}
    for s in labo.SORTIES:
        app = [r for l in lignes if l["s"] in APPRIS for r in l["lignes"][s]]
        w = logistique([r[1] for r in app], [r[2] for r in app])
        ecarts, anc, neuf = defaultdict(list), [], []
        for l in lignes:
            if l["s"] != labo.EPREUVE:
                continue
            for p, x, y in l["lignes"][s]:
                anc.append(labo.perte(p, y))
                neuf.append(labo.perte(proba(w, x), y))
                ecarts[l["date"]].append(neuf[-1] - anc[-1])
        mot, ic = verdict(ecarts)
        rapport.append(f"| {s} | {sum(anc) / len(anc):.4f} | {sum(neuf) / len(neuf):.4f} | "
                       f"{f'{ic[0]:+.4f} à {ic[1]:+.4f}' if ic else '—'} | {mot} |")
        params["familles"][s] = {"w": [round(v, 5) for v in w], "verdict": mot}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--historique", default="data/historique.json")
    ap.add_argument("--sortie", default="data/labo")
    args = ap.parse_args()
    os.makedirs(args.sortie, exist_ok=True)
    with open(args.historique, encoding="utf-8") as fh:
        histo = json.load(fh)
    labo.lire_match = lire_complet
    jeux = labo.collecter()
    feats = labo.caracteristiques(jeux)
    rapport, params = ["# Labo 2"], {}
    lignes = lignes_joueurs(jeux, feats)
    labo_joueurs(lignes, histo, rapport, params)
    labo_combos(lignes, rapport, params)
    labo_familles(jeux, feats, rapport, params)
    texte = "\n".join(rapport) + "\n"
    print(texte)
    with open(os.path.join(args.sortie, "rapport.md"), "w", encoding="utf-8") as fh:
        fh.write(texte)
    print("PARAMS " + json.dumps(params, separators=(",", ":")))


if __name__ == "__main__":
    main()
