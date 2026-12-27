#!/usr/bin/env python3
"""Labo de calibration NHL PRO (recherche : n'écrit rien en production).

Matchs  : rejoue les saisons passées avec les seules informations connues avant
          le coup d'envoi, cherche les meilleurs réglages sur 2024-25 et 2025-26,
          puis les juge UNE fois sur la saison en cours.
Joueurs : recalibre les probabilités annoncées à partir des paris réels réglés.
"""
import argparse
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(ICI)))
from engine import modele_match  # noqa: E402  (le modèle réellement en ligne)

API = "https://api-web.nhle.com/v1"
EQUIPES = ("ANA ARI BOS BUF CGY CAR CHI COL CBJ DAL DET EDM FLA LAK MIN MTL NSH NJD NYI "
           "NYR OTT PHI PIT SJS SEA STL TBL TOR UTA VAN VGK WSH WPG").split()
SAISONS = (20232024, 20242025, 20252026, 20262027)
SELECTION, EPREUVE = (20242025, 20252026), 20262027
SORTIES = ("ml", "wmx", "o55", "o65")


# ------------------------------------------------------------------ collecte
def get(url, essais=6):
    for n in range(essais):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "NHL-PRO-labo/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(min(40, 2 ** n + random.random()))
        except Exception:
            time.sleep(min(40, 2 ** n + random.random()))
    return None


def lire_match(g, pbp=None):
    pbp = pbp or get(f"{API}/gamecenter/{g['id']}/play-by-play")
    if not pbp or not pbp.get("plays"):
        return None
    dom = pbp["homeTeam"]["id"]
    buts, gardiens = [], {}
    for e in pbp["plays"]:
        type_ = e.get("typeDescKey")
        if type_ not in ("goal", "shot-on-goal"):
            continue
        if (e.get("periodDescriptor") or {}).get("periodType") == "SO":
            continue
        d = e.get("details") or {}
        tireur = "h" if d.get("eventOwnerTeamId") == dom else "a"
        if type_ == "goal":
            buts.append(tireur)
        gid = d.get("goalieInNetId")
        if gid:
            cote = "a" if tireur == "h" else "h"
            x = gardiens.setdefault(str(gid), {"cote": cote, "tirs": 0, "arrets": 0,
                                               "titulaire": cote not in
                                               [v["cote"] for v in gardiens.values()]})
            x["tirs"] += 1
            x["arrets"] += type_ != "goal"
    g["buts"], g["gardiens"] = "".join(buts), gardiens
    g["fin"] = (pbp.get("gameOutcome") or {}).get("lastPeriodType", g["fin"])
    return g


def collecter():
    jeux = {}

    def calendrier(args):
        equipe, saison = args
        d = get(f"{API}/club-schedule-season/{equipe}/{saison}") or {}
        return saison, d.get("games", [])

    with ThreadPoolExecutor(6) as ex:
        for saison, liste in ex.map(calendrier, [(t, s) for s in SAISONS for t in EQUIPES]):
            for g in liste:
                if g.get("gameType") != 2 or g.get("gameState") not in ("OFF", "FINAL"):
                    continue
                jeux[g["id"]] = {
                    "id": g["id"], "date": g["gameDate"], "season": saison,
                    "home": g["homeTeam"]["abbrev"], "away": g["awayTeam"]["abbrev"],
                    "hs": g["homeTeam"]["score"], "as": g["awayTeam"]["score"],
                    "fin": (g.get("gameOutcome") or {}).get("lastPeriodType", "REG")}
    print(f"calendrier : {len(jeux)} matchs terminés", flush=True)
    with ThreadPoolExecutor(6) as ex:
        lus = [g for g in ex.map(lire_match, list(jeux.values())) if g]
    perdus = len(jeux) - len(lus)
    print(f"feuilles de match : {len(lus)} lues, {perdus} manquantes", flush=True)
    if not lus or perdus > 0.02 * len(jeux):
        raise SystemExit("Trop de matchs manquants : résultats non fiables, arrêt.")
    incoherents = sum(1 for g in lus
                      if abs(g["buts"].count("h") - g["hs"]) + abs(g["buts"].count("a") - g["as"])
                      > (1 if g["fin"] == "SO" else 0))
    print(f"contrôle buts / score final : {incoherents} incohérences", flush=True)
    if incoherents > 0.01 * len(lus):
        raise SystemExit("Lecture des buts incohérente avec les scores, arrêt.")
    return sorted(lus, key=lambda g: (g["date"], g["id"]))


# ------------------------------------------------------------------ issues et informations d'avant-match
def issues(g):
    """Ce qui s'est réellement passé (la séance de tirs au but ne compte pas comme buts
    pour le total au-delà du but accordé au vainqueur par Winamax)."""
    ecart, mene_h, mene_a = 0, False, False
    for b in g["buts"]:
        ecart += 1 if b == "h" else -1
        mene_h |= ecart >= 3
        mene_a |= ecart <= -3
    reg = g["fin"] == "REG"
    victoire_h = g["hs"] > g["as"]
    total = len(g["buts"])                 # temps réglementaire + prolongation
    return {"ml_h": int(victoire_h),
            "wmx_h": int(mene_h or (reg and victoire_h)),
            "wmx_a": int(mene_a or (reg and not victoire_h)),
            "o55": int(total >= 6), "o65": int(total >= 7)}


def _veille(a, b):
    ta = time.mktime(time.strptime(a, "%Y-%m-%d"))
    tb = time.mktime(time.strptime(b, "%Y-%m-%d"))
    return 0 < tb - ta <= 1.5 * 86400


def caracteristiques(jeux):
    """Pour chaque match, uniquement ce qui était connu AVANT (matchs antérieurs)."""
    hist = defaultdict(list)                       # (saison, équipe) -> [(bp, bc)]
    ligue = defaultdict(lambda: [0, 0])            # saison -> [buts, matchs-équipe]
    gard = defaultdict(lambda: [0, 0])             # (saison, gardien) -> [arrêts, tirs]
    dernier = {}
    sortie = []
    for g in jeux:
        s = g["season"]
        avant = s - 10001
        ligne = {}
        for cote, equipe, lettre in (("home", g["home"], "h"), ("away", g["away"], "a")):
            cur = hist[(s, equipe)]
            prec = hist[(avant, equipe)]
            l10 = cur[-10:]
            moy = lambda lst, i: sum(x[i] for x in lst) / len(lst) if lst else None
            tit = next((k for k, v in g["gardiens"].items()
                        if v["cote"] == lettre and v.get("titulaire")), None)
            arrets = tirs = 0
            if tit:
                for saison in (avant, s):
                    a, t = gard[(saison, tit)]
                    arrets, tirs = arrets + a, tirs + t
            ligne[cote] = {"gp": len(cur), "gf": moy(cur, 0), "ga": moy(cur, 1),
                           "pgf": moy(prec, 0), "pga": moy(prec, 1),
                           "n10": len(l10), "gf10": moy(l10, 0), "ga10": moy(l10, 1),
                           "b2b": bool(equipe in dernier and _veille(dernier[equipe], g["date"])),
                           "arrets": arrets, "tirs": tirs}
        ref = ligue[avant] if ligue[avant][1] else ligue[s]
        cur = ligue[s]
        ligne["moy_ref"] = ref[0] / ref[1] if ref[1] else 3.05
        ligne["moy"] = (cur[0] + ligne["moy_ref"] * 200) / (cur[1] + 200)
        sortie.append(ligne)
        # mise à jour APRÈS la photo d'avant-match
        hist[(s, g["home"])].append((g["hs"], g["as"]))
        hist[(s, g["away"])].append((g["as"], g["hs"]))
        ligue[s][0] += g["hs"] + g["as"]
        ligue[s][1] += 2
        for k, v in g["gardiens"].items():
            gard[(s, k)][0] += v["arrets"]
            gard[(s, k)][1] += v["tirs"]
        dernier[g["home"]] = dernier[g["away"]] = g["date"]
    return sortie


# ------------------------------------------------------------------ modèle paramétrable
# réglages en ligne aujourd'hui (engine.py)
EN_LIGNE = {"k": 0, "w": 0.2, "e": 1.0, "dom": 0.04, "b2b": 0.06, "gk": 0.5,
            "gkK": 0, "ech": 1.0}
GRILLE = {"k": [0, 5, 10, 20, 35, 50, 80], "w": [0, 0.1, 0.2, 0.3],
          "e": [0.3, 0.45, 0.6, 0.75, 0.9, 1.0, 1.15], "dom": [0, 0.02, 0.04, 0.06],
          "b2b": [0, 0.03, 0.06, 0.09], "gk": [0, 0.25, 0.5, 0.75, 1.0],
          "gkK": [200, 500, 1000, 2000], "ech": [0.94, 0.97, 1.0, 1.03, 1.06]}


def buts_attendus(f, p):
    moy = f["moy"]
    stats = {}
    for cote in ("home", "away"):
        x = f[cote]
        out = []
        for cur, prec, dix in (("gf", "pgf", "gf10"), ("ga", "pga", "ga10")):
            base = x[prec] if x[prec] is not None else moy
            val = x[cur] if x[cur] is not None else base
            poids = p["k"] if x["gp"] >= 10 else max(p["k"], 20)
            val = (val * x["gp"] + base * poids) / (x["gp"] + poids) if x["gp"] + poids else base
            if x["n10"]:
                val = (1 - p["w"]) * val + p["w"] * x[dix]
            out.append(val)
        stats[cote] = out
    lam = {}
    for cote, autre, signe in (("home", "away", 1), ("away", "home", -1)):
        produit = max(0.05, stats[cote][0] / moy) * max(0.05, stats[autre][1] / moy)
        v = moy * produit ** p["e"] * p["ech"] * (1 + signe * p["dom"])
        adv = f[autre]
        if adv["tirs"] + p["gkK"] > 0:
            sv = (adv["arrets"] + 0.900 * p["gkK"]) / (adv["tirs"] + p["gkK"])
            fg = min(1.8, max(0.5, (1 - sv) / 0.100))
            v *= min(1.18, max(0.85, fg ** p["gk"]))
        if f[cote]["b2b"]:
            v *= 1 - p["b2b"]
        if f[autre]["b2b"]:
            v *= 1 + p["b2b"] / 2
        lam[cote] = min(5.5, max(1.2, v))
    return lam["home"], lam["away"]


_CACHE = {}


def probas(f, p):
    lh, la = buts_attendus(f, p)
    cle = (round(lh * 20), round(la * 20))
    if cle not in _CACHE:
        m = modele_match(cle[0] / 20, cle[1] / 20)
        _CACHE[cle] = {"ml_h": m["ml"]["home"], "wmx_h": m["wmx"]["home"],
                       "wmx_a": m["wmx"]["away"], "o55": m["total"]["plus55"],
                       "o65": m["total"]["plus65"], "barres": m["total"]["barres"]}
    return _CACHE[cle]


# ------------------------------------------------------------------ mesures et calibrations
def borne(p):
    return min(1 - 1e-6, max(1e-6, p))


def perte(p, y):
    p = borne(p)
    return -math.log(p if y else 1 - p)


def logit(p):
    p = borne(p)
    return math.log(p / (1 - p))


def appliquer_platt(p, a, b):
    z = max(-30.0, min(30.0, a * logit(p) + b))
    return 1 / (1 + math.exp(-z))


def fit_platt(lignes, ridge=1e-3):
    """Régression logistique à deux paramètres (Newton), ramenée vers l'identité."""
    xs = [(logit(p), y) for p, y in lignes]
    a, b = 1.0, 0.0
    n = len(xs)
    if not n:
        return a, b
    for _ in range(50):
        ga, gb = ridge * (a - 1), ridge * b
        haa = hbb = ridge
        hab = 0.0
        for x, y in xs:
            q = 1 / (1 + math.exp(-max(-30.0, min(30.0, a * x + b))))
            ga += (q - y) * x / n
            gb += (q - y) / n
            w = q * (1 - q) / n
            haa, hab, hbb = haa + w * x * x, hab + w * x, hbb + w
        det = haa * hbb - hab * hab
        da, db = (hbb * ga - hab * gb) / det, (haa * gb - hab * ga) / det
        a, b = a - da, b - db
        if abs(da) + abs(db) < 1e-9:
            break
    return a, b


def fit_iso(lignes, mini=40):
    """Régression isotonique (PAV) avec des blocs d'au moins `mini` observations."""
    tri = sorted(lignes)
    blocs = []
    for i in range(0, len(tri), mini):
        part = tri[i:i + mini]
        blocs.append([sum(p for p, _ in part), sum(y for _, y in part), len(part)])
        while len(blocs) > 1 and blocs[-2][1] / blocs[-2][2] >= blocs[-1][1] / blocs[-1][2]:
            x = blocs.pop()
            blocs[-1] = [u + v for u, v in zip(blocs[-1], x)]
    return [(s / n, (y + 0.5) / (n + 1)) for s, y, n in blocs]


def appliquer_iso(p, noeuds):
    if p <= noeuds[0][0]:
        return noeuds[0][1]
    for (x0, y0), (x1, y1) in zip(noeuds, noeuds[1:]):
        if p <= x1:
            return y0 + (max(y0, y1) - y0) * (p - x0) / ((x1 - x0) or 1)
    return noeuds[-1][1]


def intervalle(ecarts_par_jour, tirages=2000, graine=2026):
    """IC 95 % de l'écart moyen de perte, en rééchantillonnant des journées entières."""
    jours = [(sum(v), len(v)) for v in ecarts_par_jour.values()]
    if len(jours) < 10:
        return None
    rng = random.Random(graine)
    moyennes = []
    for _ in range(tirages):
        ech = rng.choices(jours, k=len(jours))
        moyennes.append(sum(s for s, _ in ech) / sum(n for _, n in ech))
    moyennes.sort()
    return moyennes[int(.025 * tirages)], moyennes[int(.975 * tirages)]


def paires(pr, iss, sortie):
    if sortie == "ml":
        return [(pr["ml_h"], iss["ml_h"])]
    if sortie == "wmx":
        return [(pr["wmx_h"], iss["wmx_h"]), (pr["wmx_a"], iss["wmx_a"])]
    return [(pr[sortie], iss[sortie])]


# ------------------------------------------------------------------ volet matchs
def labo_matchs(jeux, essais, rapport, params):
    feats = caracteristiques(jeux)
    iss = [issues(g) for g in jeux]
    sel = [i for i, g in enumerate(jeux) if g["season"] in SELECTION]
    epr = [i for i, g in enumerate(jeux) if g["season"] == EPREUVE]
    rapport.append(f"## Matchs\n\nRéglage sur {len(sel)} matchs (2024-25, 2025-26), "
                   f"épreuve finale sur {len(epr)} matchs de 2026-27 jamais utilisés pour régler.")

    def score(p, indices):
        total = 0.0
        for i in indices:
            pr = probas(feats[i], p)
            for s in SORTIES:
                vals = paires(pr, iss[i], s)
                total += sum(perte(q, y) for q, y in vals) / len(vals)
        return total / (len(indices) * len(SORTIES))

    rng = random.Random(2026)
    meilleur = dict(EN_LIGNE, gkK=500)
    note = score(meilleur, sel)
    for n in range(essais):
        p = {k: rng.choice(v) for k, v in GRILLE.items()}
        s = score(p, sel)
        if s < note:
            meilleur, note = p, s
    for _ in range(4):                                  # affinage réglage par réglage
        for k, valeurs in GRILLE.items():
            for v in valeurs:
                p = dict(meilleur, **{k: v})
                s = score(p, sel)
                if s < note:
                    meilleur, note = p, s
    rapport.append(f"\n{essais} combinaisons tirées puis affinées.\n\n"
                   f"- Réglages retenus : `{json.dumps(meilleur)}`\n"
                   f"- Perte sur la sélection : en ligne {score(EN_LIGNE, sel):.5f} → "
                   f"retenu {note:.5f} (plus bas = mieux)")

    rapport.append("\n### Épreuve sur 2026-27 (log loss, plus bas = mieux)\n\n"
                   "| Sortie | Hasard (fréquence passée) | En ligne | Réglé | Réglé + correction "
                   "| IC 95 % (final − en ligne) | Verdict |\n|---|---|---|---|---|---|---|")
    params["matchs"] = {"reglages": meilleur, "sorties": {}}
    jours_epr = [jeux[i]["date"] for i in epr]
    for s in SORTIES:
        lignes_sel = [x for i in sel for x in paires(probas(feats[i], meilleur), iss[i], s)]
        a, b = fit_platt(lignes_sel)
        base = sum(y for _, y in lignes_sel) / len(lignes_sel)
        pertes = {"hasard": [], "ligne": [], "regle": [], "final": []}
        ecarts = defaultdict(list)
        for jour, i in zip(jours_epr, epr):
            vl = paires(probas(feats[i], EN_LIGNE), iss[i], s)
            vr = paires(probas(feats[i], meilleur), iss[i], s)
            for (pl, y), (pr, _) in zip(vl, vr):
                pf = appliquer_platt(pr, a, b)
                for nom, q in (("hasard", base), ("ligne", pl), ("regle", pr), ("final", pf)):
                    pertes[nom].append(perte(q, y))
                ecarts[jour].append(perte(pf, y) - perte(pl, y))
        m = {k: sum(v) / len(v) for k, v in pertes.items()}
        ic = intervalle(ecarts)
        if m["final"] >= m["hasard"]:
            verdict = "ne bat pas le hasard"
        elif ic and ic[1] < 0:
            verdict = "amélioration prouvée"
        elif m["final"] < m["ligne"]:
            verdict = "mieux, sans preuve solide"
        else:
            verdict = "pas mieux"
        rapport.append(f"| {s} | {m['hasard']:.4f} | {m['ligne']:.4f} | {m['regle']:.4f} | "
                       f"{m['final']:.4f} | {f'{ic[0]:+.4f} à {ic[1]:+.4f}' if ic else '—'} | {verdict} |")
        params["matchs"]["sorties"][s] = {"a": a, "b": b, "base": base, "pertes": m,
                                          "ic": ic, "verdict": verdict}

    rapport.append("\n### Barres « réseau » : part réelle des matchs à 6 buts ou plus (2026-27)\n\n"
                   "| Barres | En ligne | Réglé |\n|---|---|---|")
    groupes = {"ligne": defaultdict(list), "regle": defaultdict(list)}
    a, b = (params["matchs"]["sorties"]["o55"][k] for k in ("a", "b"))
    for i in epr:
        groupes["ligne"][probas(feats[i], EN_LIGNE)["barres"]].append(iss[i]["o55"])
        q = appliquer_platt(probas(feats[i], meilleur)["o55"], a, b)
        groupes["regle"][1 if q < .45 else 2 if q < .55 else 3 if q < .65 else 4].append(iss[i]["o55"])
    for n in (1, 2, 3, 4):
        cel = [f"{100 * sum(v) / len(v):.0f} % ({len(v)} matchs)" if v else "aucun match"
               for v in (groupes["ligne"][n], groupes["regle"][n])]
        rapport.append(f"| {n} | {cel[0]} | {cel[1]} |")

    rapport.append("\n### Le classement des matchs à buts sert-il à quelque chose ?\n\n"
                   "Matchs triés par le modèle réglé, coupés en quatre quarts : part réelle à 6 buts ou plus.\n\n"
                   "| Saisons | Quart le plus faible | 2e | 3e | Quart le plus fort |\n|---|---|---|---|---|")
    for nom, indices in (("2024-26 (réglage)", sel), ("2026-27 (épreuve)", epr)):
        v = sorted((probas(feats[i], meilleur)["o55"], iss[i]["o55"]) for i in indices)
        cel = []
        for q in range(4):
            part = v[len(v) * q // 4:len(v) * (q + 1) // 4]
            cel.append(f"{100 * sum(y for _, y in part) / len(part):.1f} % (modèle ≥ "
                       f"{100 * appliquer_platt(part[0][0], a, b):.1f} %)")
        rapport.append(f"| {nom} | " + " | ".join(cel) + " |")

    rapport.append("\n### Vainqueur annoncé : annoncé vs réel (2026-27, garantie 3 buts)\n\n"
                   "| Tranche (réglé) | Annoncé | Réel | Paris |\n|---|---|---|---|")
    a, b = (params["matchs"]["sorties"]["wmx"][k] for k in ("a", "b"))
    tr = defaultdict(list)
    for i in epr:
        pr = probas(feats[i], meilleur)
        q, y = max((appliquer_platt(pr["wmx_h"], a, b), iss[i]["wmx_h"]),
                   (appliquer_platt(pr["wmx_a"], a, b), iss[i]["wmx_a"]))
        tr[min(7, max(4, int(q * 10)))].append((q, y))
    for k in sorted(tr):
        v = tr[k]
        rapport.append(f"| {k * 10} % et + | {100 * sum(q for q, _ in v) / len(v):.0f} % | "
                       f"{100 * sum(y for _, y in v) / len(v):.0f} % | {len(v)} |")


# ------------------------------------------------------------------ volet joueurs
def labo_joueurs(histo, rapport, params):
    picks = histo.get("picks", {})
    picks = picks.values() if isinstance(picks, dict) else picks
    par = defaultdict(list)
    for p in picks:
        if p.get("res") in ("g", "p") and 0 < (p.get("prob") or 0) < 1:
            par[p["mk"]].append((p["date"], p["prob"], int(p["res"] == "g")))
    rapport.append("\n## Joueurs (paris réels réglés)\n\nMéthode choisie sur les 75 % de journées "
                   "les plus anciennes, jugée sur les 25 % les plus récentes.\n\n"
                   "| Marché | Paris | Annoncé | Réel | Méthode | Brute | Corrigée | IC 95 % | Verdict |\n"
                   "|---|---|---|---|---|---|---|---|---|")
    params["joueurs"] = {}

    def methodes(train):
        facteur = (sum(y for _, y in train) + 8) / (sum(p for p, _ in train) + 8)
        a, b = fit_platt(train, ridge=1e-2)
        iso = fit_iso(train)
        return {"facteur": lambda p: borne(p * min(1.35, max(.55, facteur))),
                "platt": lambda p: appliquer_platt(p, a, b),
                "isotonique": lambda p: appliquer_iso(p, iso)}

    for mk, lignes in sorted(par.items(), key=lambda x: -len(x[1])):
        lignes.sort()
        jours = sorted({d for d, _, _ in lignes})
        if len(lignes) < 200 or len(jours) < 20:
            continue
        coupe = jours[int(len(jours) * .75)]
        # chaque jour est corrigé avec les seuls jours précédents
        pertes = defaultdict(lambda: defaultdict(list))
        hist = []
        par_jour = defaultdict(list)
        for d, p, y in lignes:
            par_jour[d].append((p, y))
        for d in jours:
            if len(hist) >= 100:
                for nom, f in methodes(hist).items():
                    pertes[nom][d] = [perte(f(p), y) for p, y in par_jour[d]]
                pertes["brute"][d] = [perte(p, y) for p, y in par_jour[d]]
            hist += par_jour[d]

        def moyenne(nom, apres):
            v = [x for d, l in pertes[nom].items() if (d >= coupe) == apres for x in l]
            return sum(v) / len(v) if v else float("inf")

        choix = min(("facteur", "platt", "isotonique"), key=lambda n: moyenne(n, False))
        ecarts = {d: [a - b for a, b in zip(pertes[choix][d], pertes["brute"][d])]
                  for d in pertes["brute"] if d >= coupe}
        ic = intervalle(ecarts)
        brute, corr = moyenne("brute", True), moyenne(choix, True)
        verdict = ("amélioration prouvée" if ic and ic[1] < 0 else
                   "mieux, sans preuve solide" if corr < brute else "pas mieux")
        n = len(lignes)
        annonce = sum(p for _, p, _ in lignes) / n
        reel = sum(y for _, _, y in lignes) / n
        rapport.append(f"| {mk} | {n} | {100 * annonce:.1f} % | {100 * reel:.1f} % | {choix} | "
                       f"{brute:.4f} | {corr:.4f} | "
                       f"{f'{ic[0]:+.4f} à {ic[1]:+.4f}' if ic else '—'} | {verdict} |")
        tout = [(p, y) for _, p, y in lignes]
        a, b = fit_platt(tout, ridge=1e-2)
        params["joueurs"][mk] = {"n": n, "methode": choix, "a": a, "b": b,
                                 "iso": fit_iso(tout), "verdict": verdict, "ic": ic}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--essais", type=int, default=1500)
    ap.add_argument("--historique", default="data/historique.json")
    ap.add_argument("--sortie", default="data/labo")
    args = ap.parse_args()
    os.makedirs(args.sortie, exist_ok=True)
    rapport, params = ["# Labo de calibration"], {}
    with open(args.historique, encoding="utf-8") as f:
        labo_joueurs(json.load(f), rapport, params)
    jeux = collecter()
    with open(os.path.join(args.sortie, "matchs.json"), "w") as f:
        json.dump(jeux, f, separators=(",", ":"))
    labo_matchs(jeux, args.essais, rapport, params)
    texte = "\n".join(rapport) + "\n"
    print(texte)
    with open(os.path.join(args.sortie, "rapport.md"), "w", encoding="utf-8") as f:
        f.write(texte)
    with open(os.path.join(args.sortie, "params.json"), "w") as f:
        json.dump(params, f, indent=1)
    print("PARAMS " + json.dumps(params, separators=(",", ":")))


if __name__ == "__main__":
    main()
