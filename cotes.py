"""Cotes joueurs du marché via The Odds API (source qui autorise cet usage).

    ODDS_API_KEY=... python3 cotes.py dist

Sans clé, ne fait rien. Une seule collecte par jour (quota gratuit : 500 crédits/mois) ;
les autres passages reprennent le fichier déjà publié. La cote Winamax est gardée quand la
source la fournit, sinon la moyenne des autres books.
"""
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://api.the-odds-api.com/v4/sports/icehockey_nhl/events"
SITE = "https://refonte-apple-sports-pages.nhl-pro-site.pages.dev/data/cotes.json"
BOOKS = "winamax_fr,betclic_fr,unibet_fr,pinnacle,draftkings,fanduel,betmgm,williamhill_us,betrivers,bovada"
MARCHES = {"player_points": "pointeur", "player_goal_scorer_anytime": "buteur"}
HEURE_UTC, MAX_MATCHS, RESERVE = 14, 8, 20


def cle(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", s.lower().replace("-", " ")).split()


def trouver(nom, joueurs):
    """Le joueur unique qui porte ce nom (sinon même famille et même initiale)."""
    n = cle(nom)
    if not n:
        return None
    for regle in (lambda m: m == n, lambda m: m[-1] == n[-1] and m[0][0] == n[0][0]):
        ok = [p for p in joueurs if cle(p["name"]) and regle(cle(p["name"]))]
        if len(ok) == 1:
            return ok[0]
    return None


def resumer(evenement, joueurs):
    """{id joueur: {marché: {cote, book, n}}} à partir de la réponse d'un match."""
    prix = {}
    for book in evenement.get("bookmakers", []):
        for marche in book.get("markets", []):
            mk = MARCHES.get(marche.get("key"))
            if not mk:
                continue
            for o in marche.get("outcomes", []):
                oui = (o.get("name") == "Yes" if mk == "buteur"
                       else o.get("name") == "Over" and o.get("point") == 0.5)
                p = oui and trouver(o.get("description", ""), joueurs)
                if p and isinstance(o.get("price"), (int, float)) and o["price"] > 1:
                    prix.setdefault(str(p["id"]), {}).setdefault(mk, {})[book["key"]] = o["price"]
    out = {}
    for pid, marches in prix.items():
        for mk, books in marches.items():
            winamax = books.get("winamax_fr")
            out.setdefault(pid, {})[mk] = {
                "cote": round(winamax or sum(books.values()) / len(books), 2),
                "book": "winamax" if winamax else "marché", "n": 1 if winamax else len(books)}
    return out


def lire(url):
    req = urllib.request.Request(url, headers={"User-Agent": "nhl-pro/1.0"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.load(r), r.headers.get("x-requests-remaining")


def collecter(dossier, cle_api, maintenant):
    def quand(s):
        return datetime.fromisoformat(s.replace("Z", "+00:00"))

    with open(f"{dossier}/data/index.json", encoding="utf-8") as fh:
        index = json.load(fh)
    a_venir = sorted((g for g in index["games"] if not g.get("preseason")
                      and 0 < (quand(g["startUtc"]) - maintenant).total_seconds() < 24 * 3600),
                     key=lambda g: g["startUtc"])[:MAX_MATCHS]
    if not a_venir:
        return None
    base = urllib.parse.urlencode({"apiKey": cle_api})
    evenements, _ = lire(f"{API}?{base}")
    matchs, restant = {}, None
    for g in a_venir:
        ev = next((e for e in evenements
                   if abs((quand(e["commence_time"]) - quand(g["startUtc"])).total_seconds()) < 3 * 3600
                   and abbr(e.get("home_team")) == g["home"]), None)
        if not ev:
            continue
        with open(f"{dossier}/data/jour-{g['date']}.json", encoding="utf-8") as fh:
            jour = json.load(fh)
        joueurs = next((x["players"] for x in jour["games"] if x["id"] == g["id"]), [])
        params = urllib.parse.urlencode({"apiKey": cle_api, "bookmakers": BOOKS,
                                         "markets": ",".join(MARCHES), "oddsFormat": "decimal"})
        detail, restant = lire(f"{API}/{ev['id']}/odds?{params}")
        resume = resumer(detail, joueurs)
        if resume:
            matchs[str(g["id"])] = resume
        if restant and float(restant) < RESERVE:
            break
    return {"lu": maintenant.isoformat(), "jour": maintenant.date().isoformat() if matchs else None,
            "matchs": matchs, "restant": restant}


EQUIPES = dict(zip(
    "anaheimducks bostonbruins buffalosabres calgaryflames carolinahurricanes chicagoblackhawks "
    "coloradoavalanche columbusbluejackets dallasstars detroitredwings edmontonoilers floridapanthers "
    "losangeleskings minnesotawild montrealcanadiens nashvillepredators newjerseydevils "
    "newyorkislanders newyorkrangers ottawasenators philadelphiaflyers pittsburghpenguins "
    "sanjosesharks seattlekraken stlouisblues tampabaylightning torontomapleleafs utahmammoth "
    "vancouvercanucks vegasgoldenknights washingtoncapitals winnipegjets".split(),
    "ANA BOS BUF CGY CAR CHI COL CBJ DAL DET EDM FLA LAK MIN MTL NSH NJD NYI NYR OTT PHI PIT SJS "
    "SEA STL TBL TOR UTA VAN VGK WSH WPG".split()))


def abbr(nom):
    return EQUIPES.get("".join(cle(nom)))


def main(dossier):
    cle_api = os.environ.get("ODDS_API_KEY", "").strip()
    maintenant = datetime.now(timezone.utc)
    try:
        ancien, _ = lire(SITE)
        assert isinstance(ancien.get("matchs"), dict)
    except Exception:
        ancien = None
    nouveau = None
    if cle_api and maintenant.hour >= HEURE_UTC and (ancien or {}).get("jour") != maintenant.date().isoformat():
        try:
            nouveau = collecter(dossier, cle_api, maintenant)
        except Exception as e:                      # jamais l'adresse : elle contient la clé
            print("cotes : collecte impossible", type(e).__name__, getattr(e, "code", ""))
    garde = nouveau or ancien
    if not garde:
        print("cotes : aucune (clé absente ou pas encore l'heure)")
        return
    with open(f"{dossier}/data/cotes.json", "w", encoding="utf-8") as fh:
        json.dump(garde, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"cotes : {len(garde['matchs'])} match(s), lues le {garde['lu'][:16]}, "
          f"crédits restants : {garde.get('restant')}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "dist")
