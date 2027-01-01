#!/usr/bin/env python3
"""Mémoire des paris proposés par le site, leurs résultats, et les combinés.

  python3 paris.py maj      enregistre les propositions des matchs à venir,
                            règle les matchs terminés -> data/historique.json
Appelé aussi par build_static.py pour écrire data/bilan.json et data/combines.json.

Règle d'or : une proposition n'est modifiable que jusqu'au coup d'envoi.
Après, elle est figée : le bilan ne peut pas être réécrit avec le résultat connu.
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from engine import VERSION_MODELE, simuler_jackpots

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
HISTO = os.path.join(DATA, "historique.json")
NHL = "https://api-web.nhle.com/v1"

SEUILS = {"buteur": ("g", 1), "passeur": ("a", 1), "pointeur": ("p", 1),
          "doubleButeur": ("g", 2), "tripleButeur": ("g", 3),
          "doublePointeur": ("p", 2), "triplePointeur": ("p", 3),
          "outsiderButeur": ("g", 1), "outsiderPointeur": ("p", 1), "outsiderPasseur": ("a", 1)}
EQUIPE = {"double": 1, "triple": 1, "duo15": 2, "trio15": 2}


def lire(chemin, defaut):
    try:
        with open(chemin, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return defaut


def ecrire(chemin, obj):
    with open(chemin, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, separators=(",", ":"), ensure_ascii=False)


def quand(iso):
    return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))


# ---------------------------------------------------------------- propositions
def propositions(g):
    """Tout ce que le site propose sur un match."""
    base = {"gid": g["id"], "date": g["date"], "debut": g["startUtc"],
            "match": g["home"] + " - " + g["away"]}
    out = []

    def ajoute(mk, cle, nom, prob, **plus):
        out.append(dict(base, k=f"{g['id']}:{mk}:{cle}", mk=mk, nom=nom,
                        prob=round(prob or 0, 4), **plus))

    for mk in ("buteur", "passeur", "pointeur", "doubleButeur", "tripleButeur",
               "doublePointeur", "triplePointeur"):
        n = 3 if mk in ("buteur", "passeur", "pointeur") else 1
        rows = [p for p in g["players"] if p.get(mk) and p[mk].get("rank")
                and "absent" not in p["flags"]]
        for p in sorted(rows, key=lambda p: p[mk]["rank"])[:n]:
            wx = p.get("winamaxOdds") or []
            cible = {"buteur": "Buteur", "pointeur": "1 point ou plus",
                     "passeur": "1 passe ou plus", "doubleButeur": "2 buts ou plus",
                     "tripleButeur": "3 buts ou plus", "doublePointeur": "2 points ou plus",
                     "triplePointeur": "3 points ou plus"}.get(mk)
            cotes = [o for o in wx if cible and o.get("target") == cible
                     and isinstance(o.get("odds"), (int, float)) and not isinstance(o.get("odds"), bool)
                     and o.get("odds") > 1 and o.get("available") is not False]
            ajoute(mk, p["id"], p["name"], p[mk]["prob"], pid=p["id"], eq=p["abbr"],
                   palier=p[mk].get("palier"), winamaxOdds=cotes,
                   winamaxOdd=(cotes[0].get("odds") if len(cotes) == 1 else None),
                   oddsVerified=(len(cotes) == 1))
    for mk, champ, cible in (("outsiderButeur", "outsidersButeur", "Buteur"),
                              ("outsiderPointeur", "outsidersPointeur", "1 point ou plus"),
                              ("outsiderPasseur", "outsidersPasseur", "1 passe ou plus")):
        for o in g.get(champ) or []:
            player = next((x for x in g["players"] if str(x.get("id")) == str(o["id"])), None)
            wx = (player or {}).get("winamaxOdds") or []
            cotes = [x for x in wx if x.get("target") == cible
                     and isinstance(x.get("odds"), (int, float)) and not isinstance(x.get("odds"), bool)
                     and x.get("odds") > 1 and x.get("available") is not False]
            ajoute(mk, o["id"], o["name"], o["prob"], pid=o["id"], eq=o["abbr"],
                   palier=o.get("palier"), winamaxOdds=cotes,
                   winamaxOdd=(cotes[0].get("odds") if len(cotes) == 1 else None),
                   oddsVerified=(len(cotes) == 1))
    for cote in ("away", "home"):
        for mk in EQUIPE:
            c = ((g.get("combos") or {}).get(cote) or {}).get(mk)
            if c:
                sep = " + " if EQUIPE[mk] == 2 else " ou "
                ajoute(mk, g[cote], sep.join(m["name"] for m in c["members"]), c["prob"],
                       pids=[m["id"] for m in c["members"]], eq=g[cote], palier=c.get("palier"),
                       winamaxOdds=c.get("winamaxOdds") or [])
    m = g.get("match")
    if m:
        for mk, lab in (("ml", "fin de match"), ("wmx", "garantie Winamax 3 buts")):
            cote = "home" if m[mk]["home"] >= m[mk]["away"] else "away"
            ajoute(mk, "v", f"{g[cote]} vainqueur ({lab})", m[mk][cote], cote=cote, eq=g[cote])
        plus = m["total"]["plus55"] >= 0.5
        ajoute("total", "v", ("Plus" if plus else "Moins") + " de 5,5 buts",
               m["total"]["plus55"] if plus else 1 - m["total"]["plus55"], plus=plus)
    return out


# ------------------------------------------------------------------- combinés
def _cote_totale(legs):
    """Produit des cotes Winamax individuelles exactes ; None si une jambe manque."""
    odds = [leg.get("winamaxOdd") for leg in legs]
    if not odds or any(not isinstance(x, (int, float)) or isinstance(x, bool) or x <= 1 for x in odds):
        return None
    total = 1.0
    for odd in odds:
        total *= float(odd)
    return round(total, 4)


def _meilleures(g):
    """Les jambes candidates d'un match pour un combiné (marchés jouables)."""
    props = propositions(g)
    vus, out = set(), []
    for p in sorted(props, key=lambda p: -p["prob"]):
        # Un combiné ne contient que des sélections avec une cote Winamax exacte.
        odd = p.get("winamaxOdd")
        if not p.get("oddsVerified") or not isinstance(odd, (int, float)) or isinstance(odd, bool) or odd <= 1:
            continue
        if p["mk"] in ("buteur", "passeur", "pointeur"):
            if p["mk"] not in vus:
                vus.add(p["mk"])
                out.append(p)
    return out


def tickets_jackpot(g):
    """Ne publie que les MyMatch dont chaque jambe possède une cote Winamax exacte."""
    base = {"gid": g["id"], "date": g["date"], "debut": g["startUtc"],
            "match": g["home"] + " - " + g["away"]}
    out = []
    for t in g.get("jackpots") or []:
        legs = [dict(base, **leg) for leg in t.get("legs") or []]
        if not legs or any(not leg.get("oddsVerified") or leg.get("winamaxOdd") is None for leg in legs):
            continue
        cote_totale = _cote_totale(legs)
        if cote_totale is None:
            continue
        out.append({"k": f"{g['id']}:jp:{t['code']}", "date": g["date"], "code": t["code"],
                    "type": "jackpot", "titre": t["titre"], "note": t["note"], "prob": t["prob"],
                    "match": base["match"], "legs": legs, "coteWinamax": cote_totale,
                    "oddsComplete": True})
    return out


# ------------------------------------------- jackpots sur plusieurs matchs
def nb_selections(buts):
    """Plus un match promet de buts, plus on y prend de sélections."""
    return 2 if buts < 5.5 else 3 if buts < 6.0 else 4 if buts < 6.5 else 5


def _vivier(g):
    ok = [p for p in g.get("players", []) if "absent" not in p["flags"] and not p.get("recrue")]

    def classes(mk):
        return sorted((p for p in ok if p[mk].get("rank")), key=lambda p: -(p[mk]["prob"] or 0))

    def outsiders(cle):
        ids = [o["id"] for o in g.get(cle) or []]
        return [p for i in ids for p in ok if p["id"] == i]

    return ok, classes, outsiders


def _cote_winamax_jambe(g, mk, joueurs):
    """Retourne uniquement une cote exacte pour le marché et les joueurs de la jambe."""
    cible = {"buteur": "Buteur", "pointeur": "1 point ou plus",
             "passeur": "1 passe ou plus", "multi": "Double chance buteur"}.get(mk)
    if not cible or not joueurs:
        return None
    candidats = []
    if len(joueurs) == 1:
        for row in joueurs[0].get("winamaxOdds") or []:
            if (row.get("target") == cible and isinstance(row.get("odds"), (int, float))
                    and not isinstance(row.get("odds"), bool) and row.get("odds") > 1
                    and row.get("available") is not False):
                candidats.append(row)
    else:
        import re
        import unicodedata
        def normalise_nom(value):
            value = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
            return re.sub(r"[^a-z0-9 ]", " ", value).split()
        def resout_abrege(label):
            parts = normalise_nom(label)
            if len(parts) < 2:
                return None
            hits = []
            for player in g.get("players") or []:
                full = normalise_nom(player.get("name"))
                if len(full) >= 2 and full[-1] == parts[-1] and (
                        full[0] == parts[0] or (len(parts[0]) == 1 and full[0].startswith(parts[0]))):
                    hits.append(player)
            return hits[0] if len(hits) == 1 else None
        wanted = {str(p.get("id")) for p in joueurs}
        for row in g.get("winamaxMarkets") or []:
            if (row.get("target") != cible or not isinstance(row.get("odds"), (int, float))
                    or isinstance(row.get("odds"), bool) or row.get("odds") <= 1
                    or row.get("available") is False):
                continue
            parts = re.split(r"\s+(?:ou|et)\s+|\s*\+\s*", str(row.get("player") or ""), flags=re.I)
            found = [resout_abrege(x.strip()) for x in parts if x.strip()]
            if len(found) == len(joueurs) and all(found) and {str(p["id"]) for p in found} == wanted:
                candidats.append(row)
    return candidats[0] if len(candidats) == 1 else None


def _jambe(g, mk, joueurs, outsider=False):
    nom = " ou ".join(p["name"] for p in joueurs)
    suffixe = {"multi": " buteur (multichance)", "buteur": " buteur", "pointeur": " marque un point"}[mk]
    cote = _cote_winamax_jambe(g, mk, joueurs)
    return {"mk": mk, "pids": [p["id"] for p in joueurs], "eq": joueurs[0]["abbr"], "nom": nom + suffixe,
            "outsider": outsider, "gid": g["id"], "date": g["date"], "debut": g["startUtc"],
            "match": g["home"] + " - " + g["away"], "winamaxOdds": [cote] if cote else [],
            "winamaxOdd": cote.get("odds") if cote else None, "oddsVerified": bool(cote),
            "buts": round(g["match"]["lamHome"] + g["match"]["lamAway"], 1)}


def _pointeurs(g, n, pris=()):
    """n pointeurs : les plus probables, dont un outsider dès qu'il y en a trois."""
    ok, classes, outsiders = _vivier(g)
    pris = set(pris)
    out = next((p for p in outsiders("outsidersPointeur") if p["id"] not in pris), None) if n >= 3 else None
    surs = [p for p in classes("pointeur") if p["id"] not in pris and p is not out]
    legs = [_jambe(g, "pointeur", [p]) for p in surs[:n - bool(out)]]
    return legs + ([_jambe(g, "pointeur", [out], True)] if out else [])


def _multichances(g):
    _ok, classes, _o = _vivier(g)
    l = classes("buteur")
    paires = 2 if g["match"]["lamHome"] + g["match"]["lamAway"] >= 6.3 else 1
    return [_jambe(g, "multi", l[i:i + 2]) for i in range(0, 2 * paires, 2) if len(l[i:i + 2]) == 2]


def _buteur_et_pointeurs(g):
    _ok, classes, outsiders = _vivier(g)
    buteur = (outsiders("outsidersButeur") or classes("buteur"))[:1]
    if not buteur:
        return []
    n = nb_selections(g["match"]["lamHome"] + g["match"]["lamAway"])
    return ([_jambe(g, "buteur", buteur, bool(g.get("outsidersButeur")))]
            + _pointeurs(g, n - 1, [buteur[0]["id"]]))


def _probabilite(jeux, legs):
    """Les sélections d'un même match sont simulées ensemble ; les matchs entre
    eux sont indépendants, leurs probabilités se multiplient."""
    total = 1.0
    for gid in {leg["gid"] for leg in legs}:
        g = jeux[gid]
        joueurs = {p["id"]: {"cote": "home" if p["abbr"] == g["home"] else "away",
                             "g": p["buteur"]["prob"] or 0.0, "a": p["passeur"]["prob"] or 0.0,
                             "pt": p["pointeur"]["prob"] or 0.0}
                   for p in g["players"]}
        total *= simuler_jackpots(g["match"], joueurs, [[l for l in legs if l["gid"] == gid]], gid)[0]
    return float(f"{total:.4g}")


def jackpots_soiree(analyse, maintenant=None):
    maintenant = maintenant or datetime.now(timezone.utc)
    jours = {}
    for g in analyse["games"]:
        if quand(g["startUtc"]) > maintenant and not g.get("preseason") and g.get("match"):
            jours.setdefault(g["date"], []).append(g)
    out = []
    for date, liste in sorted(jours.items())[:2]:          # ce soir et demain
        jeux = {g["id"]: g for g in liste}
        riches = sorted(liste, key=lambda g: -(g["match"]["lamHome"] + g["match"]["lamAway"]))
        for code, titre, note, choix, jambes in (
            ("s-raisonnable", "Le raisonnable", "Les 3 matchs les plus ouverts, 2 pointeurs chacun.",
             riches[:3], lambda g: _pointeurs(g, 2)),
            ("s-pointeurs", "Soirée pointeurs", "Jusqu'à 6 matchs : de 2 à 5 pointeurs selon les buts annoncés.",
             riches[:6], lambda g: _pointeurs(g, nb_selections(g["match"]["lamHome"] + g["match"]["lamAway"]))),
            ("s-mix", "Buteur + pointeurs", "Les 3 matchs les plus ouverts : un buteur et des pointeurs chacun.",
             riches[:3], _buteur_et_pointeurs),
            ("s-multi", "Tournée multichance", "Un « A ou B buteur » par match, deux dans les matchs à buts.",
             riches[:10], _multichances),
        ):
            legs = [leg for g in sorted(choix, key=lambda g: g["startUtc"]) for leg in jambes(g)]
            # Les tickets incomplets sont écartés : pas de cote totale fictive.
            if len({leg["gid"] for leg in legs}) < 2 or any(
                    not leg.get("oddsVerified") or leg.get("winamaxOdd") is None for leg in legs):
                continue
            prob = _probabilite(jeux, legs)
            if prob > 0:
                cote_totale = _cote_totale(legs)
                if cote_totale is None:
                    continue
                out.append({"k": f"{date}:{code}", "date": date, "code": code, "type": "jackpot",
                            "titre": titre, "note": note, "match": "", "legs": legs, "prob": prob,
                            "coteWinamax": cote_totale, "oddsComplete": cote_totale is not None})
    return out


def combines(analyse, maintenant=None):
    """Combinés proposés par soirée. Une seule jambe par match, pour éviter les
    sélections liées entre elles."""
    maintenant = maintenant or datetime.now(timezone.utc)
    jours = {}
    for g in analyse["games"]:
        if quand(g["startUtc"]) > maintenant and not g.get("preseason") and g.get("match"):
            jours.setdefault(g["date"], []).append(g)
    out = []
    for date, jeux in sorted(jours.items())[:7]:
        cand = [p for g in jeux for p in _meilleures(g)]

        def choisir(filtre, n, mini=2):
            pris, matchs = [], set()
            for p in sorted(filter(filtre, cand), key=lambda p: -p["prob"]):
                if p["gid"] not in matchs:
                    matchs.add(p["gid"])
                    pris.append(p)
                if len(pris) == n:
                    break
            return pris if len(pris) >= mini else []

        buts = {g["id"]: g["match"]["total"]["barres"] for g in jeux}
        for code, titre, note, legs in (
            ("sur", "Le plus sûr", "Les 3 sélections les plus probables, sur 3 matchs différents.",
             choisir(lambda p: True, 3)),
            ("vainqueurs", "Vainqueurs", "Résultat avec garantie Winamax 3 buts d'écart.",
             choisir(lambda p: p["mk"] == "wmx", 3)),
            ("buts", "Soirée à buts", "Buteurs pris dans les matchs à 3 ou 4 barres.",
             choisir(lambda p: p["mk"] == "buteur" and buts[p["gid"]] >= 3, 3)),
            ("systeme", "Base système", "Jusqu'à 6 matchs, une sélection chacun : à jouer en système.",
             choisir(lambda p: p["mk"] in ("pointeur", "wmx", "buteur", "double"), 6, 4)),
        ):
            if not legs:
                continue
            # dist[k] = probabilité d'avoir exactement k jambes gagnantes
            dist = [1.0]
            for leg in legs:
                dist = [(dist[k] if k < len(dist) else 0) * (1 - leg["prob"])
                        + (dist[k - 1] * leg["prob"] if k else 0) for k in range(len(dist) + 1)]
            cote_totale = _cote_totale(legs)
            if cote_totale is None:
                continue
            out.append({"k": f"{date}:{code}", "date": date, "code": code, "titre": titre,
                        "note": note, "legs": legs, "prob": round(dist[-1], 4),
                        "coteWinamax": cote_totale, "oddsComplete": cote_totale is not None,
                        "auMoins": [round(sum(dist[k:]), 4) for k in range(len(dist))]})
    return out


# ------------------------------------------------------------- enregistrement
def enregistrer(histo, analyse, maintenant):
    picks = histo.setdefault("picks", {})
    tickets = histo.setdefault("tickets", {})
    a_venir = [g for g in analyse["games"]
               if quand(g["startUtc"]) > maintenant and not g.get("preseason")
               # on ne garde que les 36 h à venir : au-delà, les données bougeront
               and quand(g["startUtc"]) < maintenant + timedelta(hours=36)]
    ouverts = {g["id"] for g in a_venir}
    anciennes = {k: p for k, p in picks.items() if p.get("winamaxOdd")}
    for k in [k for k, p in picks.items() if p["gid"] in ouverts and p.get("debut") and quand(p["debut"]) > maintenant]:
        del picks[k]
    for g in a_venir:
        for p in propositions(g):
            vieux = anciennes.get(p["k"])
            if vieux and not p.get("winamaxOdd"):   # une cote déjà relevée n'est pas perdue
                p.update(winamaxOdd=vieux["winamaxOdd"], winamaxOdds=vieux.get("winamaxOdds") or [],
                         oddsVerified=True)
            picks[p["k"]] = dict(p, v=VERSION_MODELE)
    for k in [k for k, t in tickets.items() if t.get("type") == "jackpot"
              and any(x["gid"] in ouverts for x in t["legs"])
              and min(quand(x["debut"]) for x in t["legs"]) > maintenant]:
        del tickets[k]
    for g in a_venir:
        for t in tickets_jackpot(g):
            tickets[t["k"]] = t
    dates = {g["date"] for g in a_venir}
    for t in combines(analyse, maintenant) + jackpots_soiree(analyse, maintenant):
        vieux = tickets.get(t["k"])
        # un combiné est figé dès que son premier match a commencé
        if t["date"] in dates and not (vieux and min(quand(x["debut"]) for x in vieux["legs"]) <= maintenant):
            tickets[t["k"]] = t


def reprendre_archive(histo, verifs):
    """Les résultats déjà vérifiés par l'ancien bot alimentent le bilan."""
    picks = histo.setdefault("picks", {})
    connus = {p["date"] for p in picks.values() if not p.get("archive")}
    equiv = {"duo": "double", "trio": "triple"}
    for v in verifs or []:
        mk = equiv.get(v.get("mk"), v.get("mk"))
        if v.get("jour") in connus or mk not in {*SEUILS, *EQUIPE} or "hit" not in v:
            continue
        cle = v.get("id") or v.get("name")
        k = f"{v.get('gid')}:{mk}:{cle}"
        picks.setdefault(k, {"k": k, "gid": v.get("gid"), "date": v["jour"], "mk": mk,
                             "nom": v.get("name"), "prob": v.get("prob") or 0, "match": "",
                             "palier": v.get("pal"), "res": "g" if v["hit"] else "p",
                             "archive": True})


# ------------------------------------------------------------------ règlement
def chercher(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (NHL-Pronos)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode())


def feuille(gid, get=chercher):
    """Résultat d'un match terminé, ou None s'il n'est pas fini."""
    box = get(f"{NHL}/gamecenter/{gid}/boxscore")
    if box.get("gameScheduleState") in ("PPD", "CNCL"):
        return {"annule": True}
    if box.get("gameState") not in ("OFF", "FINAL"):
        return None
    joueurs = {}
    for cote in ("awayTeam", "homeTeam"):
        for ligne in ("forwards", "defense"):
            for j in (box.get("playerByGameStats", {}).get(cote, {}) or {}).get(ligne, []):
                joueurs[j["playerId"]] = {"g": j.get("goals", 0), "a": j.get("assists", 0),
                                          "p": j.get("points", 0)}
    score = {c: box[c + "Team"]["score"] for c in ("away", "home")}
    prolong = (box.get("gameOutcome") or {}).get("lastPeriodType", "REG") != "REG"
    mene = {"away": 0, "home": 0}
    for e in get(f"{NHL}/gamecenter/{gid}/play-by-play").get("plays", []):
        if e.get("typeDescKey") == "goal" and (e.get("periodDescriptor") or {}).get("periodType") != "SO":
            d = e["details"]
            mene["home"] = max(mene["home"], d["homeScore"] - d["awayScore"])
            mene["away"] = max(mene["away"], d["awayScore"] - d["homeScore"])
    return {"joueurs": joueurs, "score": score, "prolong": prolong, "mene": mene}


def verdict(p, f):
    """'g' gagné, 'p' perdu, 'a' annulé (match reporté ou joueur absent)."""
    if f.get("annule"):
        return "a"
    mk, s = p["mk"], f["score"]
    if mk in ("ml", "wmx"):
        moi, lui = p["cote"], "home" if p["cote"] == "away" else "away"
        gagne = s[moi] > s[lui]
        if mk == "wmx":                       # 60 minutes ou 3 buts d'avance
            gagne = (gagne and not f["prolong"]) or f["mene"][moi] >= 3
        return "g" if gagne else "p"
    if mk == "total":
        return "g" if (s["away"] + s["home"] >= 6) == p["plus"] else "p"
    if mk == "multi":                         # buteur multichance
        la = [f["joueurs"][i] for i in p["pids"] if i in f["joueurs"]]
        if not la:
            return "a"
        return "g" if any(j["g"] for j in la) else "p"
    if mk in EQUIPE:
        la = [f["joueurs"][i] for i in p.get("pids", []) if i in f["joueurs"]]
        if not la:
            return "a"
        return "g" if sum(j["g"] for j in la) >= EQUIPE[mk] else "p"
    j = f["joueurs"].get(p.get("pid") or (p.get("pids") or [None])[0])
    if j is None:
        return "a"
    champ, seuil = SEUILS[mk]
    return "g" if j[champ] >= seuil else "p"


def regler(histo, maintenant, get=chercher):
    feuilles = {}

    def de(gid):
        if gid not in feuilles:
            try:
                feuilles[gid] = feuille(gid, get)
            except Exception as exc:            # on retentera au prochain passage
                print(f"  !! match {gid} non réglé : {exc}")
                feuilles[gid] = None
        return feuilles[gid]

    def mur(p):
        return not p.get("res") and quand(p["debut"]) < maintenant - timedelta(hours=2)

    for p in histo.get("picks", {}).values():
        if mur(p) and de(p["gid"]):
            p["res"] = verdict(p, de(p["gid"]))
    for t in histo.get("tickets", {}).values():
        if t.get("res"):
            continue
        for leg in t["legs"]:
            if mur(leg) and de(leg["gid"]):
                leg["res"] = verdict(leg, de(leg["gid"]))
        res = [leg.get("res") for leg in t["legs"]]
        if all(res):
            joues = [r for r in res if r != "a"]
            # chez Winamax, une sélection annulée annule tout le MyMatch de ce
            # match ; les autres matchs du combiné continuent
            if t.get("type") == "jackpot":
                annules = {leg["gid"] for leg in t["legs"] if leg["res"] == "a"}
                joues = [leg["res"] for leg in t["legs"] if leg["gid"] not in annules]
            t["res"] = "a" if not joues else "g" if all(r == "g" for r in joues) else "p"


# ---------------------------------------------------------------------- bilan
def compte(rows):
    regles = [p for p in rows if p.get("res") in ("g", "p")]
    n = len(regles)
    return {"n": n, "g": sum(p["res"] == "g" for p in regles),
            "annonce": round(sum(p["prob"] for p in regles) / n, 4) if n else 0,
            "attente": sum(not p.get("res") for p in rows),
            "annules": sum(p.get("res") == "a" for p in rows)}


def bilan(histo):
    picks = list(histo.get("picks", {}).values())
    tickets = list(histo.get("tickets", {}).values())

    def par(cle):
        groupes = {}
        for p in picks:
            groupes.setdefault(cle(p), []).append(p)
        return {str(k): compte(v) for k, v in groupes.items() if k is not None}

    def tranche(p):
        return ("70 % et plus" if p["prob"] >= .7 else "50 à 69 %" if p["prob"] >= .5
                else "30 à 49 %" if p["prob"] >= .3 else "moins de 30 %")

    # par jour et par type : [réglés, gagnés, somme des % annoncés, en attente],
    # pour que le site recalcule n'importe quelle catégorie sur n'importe quelle période
    detail = {}
    for p in picks + [dict(t, mk=t.get("type", "combine")) for t in tickets]:
        x = detail.setdefault(p["date"], {}).setdefault(p["mk"], [0, 0, 0, 0])
        if p.get("res") in ("g", "p"):
            x[0] += 1
            x[1] += p["res"] == "g"
            x[2] = round(x[2] + (p.get("prob") or 0), 4)
        elif not p.get("res"):
            x[3] += 1

    suivi = {}
    for p in picks:
        if p.get("v") != VERSION_MODELE:
            continue
        # [réglés, gagnés, somme annoncée, variance attendue, en attente]
        x = suivi.setdefault(p["mk"], [0, 0, 0, 0, 0])
        if p.get("res") in ("g", "p"):
            x[0] += 1
            x[1] += p["res"] == "g"
            x[2] = round(x[2] + p["prob"], 4)
            x[3] = round(x[3] + p["prob"] * (1 - p["prob"]), 4)
        elif not p.get("res"):
            x[4] += 1

    return {"suivi": suivi, "detail": detail, "total": compte(picks), "marches": par(lambda p: p["mk"]), "tranches": par(tranche),
            "paliers": par(lambda p: p.get("palier")), "combines": compte([t for t in tickets if t.get("type") != "jackpot"]),
            "jours": par(lambda p: p["date"])}


def maj():
    analyse = lire(os.path.join(DATA, "analyse.json"), None)
    if not analyse:
        print("data/analyse.json absent : lance d'abord engine.py")
        return 1
    histo = lire(HISTO, {})          # JSON illisible -> erreur : on n'écrase rien
    maintenant = datetime.now(timezone.utc)
    reprendre_archive(histo, lire(os.path.join(DATA, "verifs.json"), []))
    regler(histo, maintenant)
    enregistrer(histo, analyse, maintenant)
    ecrire(HISTO, histo)
    t = compte(list(histo["picks"].values()))
    print(f"historique : {len(histo['picks'])} paris, {t['n']} réglés ({t['g']} gagnés), "
          f"{t['attente']} en attente, {len(histo['tickets'])} combinés")
    return 0


def publier(analyse, out):
    """Fichiers lus par le site : bilan global, détail par jour, combinés."""
    histo = lire(HISTO, {})
    b = bilan(histo)
    ecrire(os.path.join(out, "bilan.json"), b)
    for date in b["jours"]:
        ecrire(os.path.join(out, f"bilan-{date}.json"), {
            "picks": [p for p in histo.get("picks", {}).values() if p["date"] == date],
            "tickets": [t for t in histo.get("tickets", {}).values() if t["date"] == date]})
    ecrire(os.path.join(out, "combines.json"), {"combines": combines(analyse) + jackpots_soiree(analyse)})


if __name__ == "__main__":
    sys.exit(maj() if sys.argv[1:] == ["maj"] else print(__doc__))
