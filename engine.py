"""
Moteur d'analyse NHL — transforme data/pronos.json en data/analyse.json.

Logique (dans l'ordre) :
  1. taux par match : buts, passes, tirs, séparés 5 contre 5 / avantage numérique
  2. efficacité de tir RÉGRESSÉE vers la moyenne des 5 dernières saisons + la ligue
     -> détecte un % de tir intenable (risque) ou une réussite froide (opportunité)
  3. ajustements adverses : gardien (ARR % vs ligue, en part des tirs qui passent),
      défense (BP/match, tirs concédés), désavantage numérique adverse
  4. forme des 5 derniers matchs + absence + back-to-back
  5. buts / passes / points ATTENDUS par match, puis probabilité par loi de Poisson
  6. score, indice de confiance à 5 paliers, justification chiffrée courte

Usage:  python3 engine.py
"""
import sys
import json
import unicodedata
import time
import math
import os
import re
from datetime import date, datetime, timedelta
import bisect
import random

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
MIN_GP = 3
PALIERS = [(88, 5), (75, 4), (62, 3), (50, 2), (0, 1)]
UNITE = {"buteur": ("g", "buts"), "passeur": ("a", "passes"), "pointeur": ("pts", "points")}

# franchiseName (API stats) -> abréviation
FR2ABBR = {
    "Anaheim Ducks": "ANA", "Boston Bruins": "BOS", "Buffalo Sabres": "BUF",
    "Calgary Flames": "CGY", "Carolina Hurricanes": "CAR", "Chicago Blackhawks": "CHI",
    "Colorado Avalanche": "COL", "Columbus Blue Jackets": "CBJ", "Dallas Stars": "DAL",
    "Detroit Red Wings": "DET", "Edmonton Oilers": "EDM", "Florida Panthers": "FLA",
    "Los Angeles Kings": "LAK", "Minnesota Wild": "MIN", "Montréal Canadiens": "MTL",
    "Nashville Predators": "NSH", "New Jersey Devils": "NJD", "New York Islanders": "NYI",
    "New York Rangers": "NYR", "Ottawa Senators": "OTT", "Philadelphia Flyers": "PHI",
    "Pittsburgh Penguins": "PIT", "San Jose Sharks": "SJS", "Seattle Kraken": "SEA",
    "St. Louis Blues": "STL", "Tampa Bay Lightning": "TBL", "Toronto Maple Leafs": "TOR",
    "Utah Mammoth": "UTA", "Vancouver Canucks": "VAN", "Vegas Golden Knights": "VGK",
    "Washington Capitals": "WSH", "Winnipeg Jets": "WPG",
}


def toi_sec(s):
    """Accepte les secondes (float, format API stats) et les chaînes "MM:SS" (game-log)."""
    if s is None or s == "":
        return 0
    if isinstance(s, (int, float)):
        return float(s)
    p = str(s).split(":")
    try:
        if len(p) == 2:
            return int(p[0]) * 60 + int(p[1])
        if len(p) == 3:
            return int(p[0]) * 3600 + int(p[1]) * 60 + int(p[2])
    except ValueError:
        return 0
    return 0


def js_round(x, nd=1):
    """Arrondi demi-supérieur, identique à Math.round(x*10)/10 en JavaScript.
    Le round() de Python arrondit au pair et ferait diverger les égalités de score."""
    f = 10 ** nd
    return math.floor(x * f + 0.5) / f


def clamp(x, lo=0.5, hi=1.6):
    return max(lo, min(hi, x))


def palier(c):
    for seuil, n in PALIERS:
        if c >= seuil:
            return n
    return 1


def etoiles(n):
    return "★" * n + "☆" * (5 - n)


def _nrm(s):
    import unicodedata as _ud
    return _ud.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode().lower().strip()


_NEWS_CACHE = {}


def news_par_abbr(raw):
    """Blessés ESPN → {ABBR: {nom_normalisé: entrée}} (plein nom + nom de famille)."""
    if not _NEWS_CACHE:
        for ab, lst in (raw.get("newsBlesses") or {}).items():
            mp = {}
            for e in lst:
                nm = _nrm(e.get("name"))
                if nm:
                    mp[nm] = e
                    fam = nm.split()[-1]
                    if len(fam) > 3:
                        mp.setdefault(fam, e)
            _NEWS_CACHE[ab] = mp
    return _NEWS_CACHE


def poisson_geq(lam, k):
    """P(X >= k), stable aussi pour les événements extrêmement rares."""
    if k <= 0:
        return 1.0
    if lam <= 0:
        return 0.0
    if lam < k:
        # Somme directe de la queue : évite 1-CDF, qui annule les petites valeurs.
        term = math.exp(-lam + k * math.log(lam) - math.lgamma(k + 1))
        total = term
        i = k
        for _ in range(100000):
            i += 1
            term *= lam / i
            total += term
            if term <= total * 1e-15:
                break
        return min(1.0, max(0.0, total))
    # Ici la queue n'est pas minuscule : le complément de la CDF est stable.
    cdf = term = math.exp(-lam)
    for i in range(1, k):
        term *= lam / i
        cdf += term
    return min(1.0, max(0.0, 1.0 - cdf))

def probabilite_seuil_winamax(player, target):
    """Probabilité affichée par le modèle pour le même marché Winamax."""
    model_keys = {
        "2 buts ou plus": "doubleButeur",
        "3 buts ou plus": "tripleButeur",
        "2 points ou plus": "doublePointeur",
        "3 points ou plus": "triplePointeur",
    }
    if target in model_keys:
        return (player.get(model_keys[target]) or {}).get("prob")
    lm = player.get("lambda") or {}
    if target == "2 passes ou plus":
        return poisson_geq(lm.get("a") or 0, 2)
    if target == "3 passes ou plus":
        return poisson_geq(lm.get("a") or 0, 3)
    return None


# ---------- modèle de MATCH : vainqueur, garantie Winamax, total de buts ----------
def _pois(lam, n):
    return math.exp(-lam) * lam ** n / math.factorial(n)


def _forme_equipe(raw, abbr, ref, cur, champ, defaut):
    """Moyenne par match : saison en cours régressée vers la saison de référence
    (poids de 20 matchs), puis 20 % de forme sur les 10 derniers si connue."""
    def ligne(saison):
        for r in raw.get("teamStats", {}).get(saison, []):
            if FR2ABBR.get(r.get("franchiseName")) == abbr:
                return r
        return {}
    base = ligne(ref).get(champ) or defaut
    now = ligne(cur)
    gp = now.get("gamesPlayed") or 0
    val = base if cur == ref else ((now.get(champ) or base) * gp + base * 20) / (gp + 20)
    l10 = (raw.get("standings") or {}).get(abbr) or {}
    cle = "l10GF" if champ == "goalsForPerGame" else "l10GA"
    if l10.get("l10GP"):
        val = 0.8 * val + 0.2 * l10.get(cle, 0) / l10["l10GP"]
    return val


def modele_match(lam_h, lam_a):
    """Probabilités d'un match à partir des buts attendus (60 min, Poisson).
    · reg : résultat du temps réglementaire (domicile / nul / extérieur)
    · ml  : vainqueur, prolongation et tirs au but compris
    · wmx : « Résultat » avec la garantie 3 buts d'écart : gagné si l'équipe mène
            de 3 buts à n'importe quel moment OU gagne en 60 minutes."""
    NMAX = 14
    ph = [_pois(lam_h, i) for i in range(NMAX)]
    pa = [_pois(lam_a, i) for i in range(NMAX)]
    reg_h = reg_n = reg_a = over55 = over65 = 0.0
    for i in range(NMAX):
        for j in range(NMAX):
            p = ph[i] * pa[j]
            if i > j:
                reg_h += p
            elif i < j:
                reg_a += p
            else:
                reg_n += p
            total = i + j + (1 if i == j else 0)      # la prolongation ajoute 1 but
            if total >= 6:
                over55 += p
            if total >= 7:
                over65 += p
    tot = reg_h + reg_n + reg_a
    reg_h, reg_n, reg_a, over55, over65 = (x / tot for x in (reg_h, reg_n, reg_a, over55, over65))
    part_h = 0.25 + 0.5 * lam_h / (lam_h + lam_a)     # prolongation : proche du 50/50

    # ordre des buts : marche aléatoire, pour savoir si une équipe a mené de 3
    lam = lam_h + lam_a
    q = lam_h / lam
    wmx_h = wmx_a = 0.0
    etats = {(0, False, False): 1.0}                  # (écart, dom a mené de 3, ext a mené de 3)
    for n in range(2 * NMAX):
        pn = _pois(lam, n)
        for (d, h3, a3), p in etats.items():
            if h3 or d > 0:
                wmx_h += pn * p
            if a3 or d < 0:
                wmx_a += pn * p
        suivant = {}
        for (d, h3, a3), p in etats.items():
            for pas, pp in ((1, q), (-1, 1 - q)):
                nd = d + pas
                k = (nd, h3 or nd >= 3, a3 or nd <= -3)
                suivant[k] = suivant.get(k, 0.0) + p * pp
        etats = suivant

    barres = 1 if over55 < 0.45 else 2 if over55 < 0.55 else 3 if over55 < 0.65 else 4
    r = lambda x: round(min(0.999, x), 4)
    return {
        "lamHome": round(lam_h, 2), "lamAway": round(lam_a, 2),
        "reg": {"home": r(reg_h), "draw": r(reg_n), "away": r(reg_a)},
        "ml": {"home": r(reg_h + reg_n * part_h), "away": r(reg_a + reg_n * (1 - part_h))},
        "wmx": {"home": r(wmx_h), "away": r(wmx_a)},
        "total": {"attendu": round(lam + reg_n, 2), "plus55": r(over55), "plus65": r(over65),
                  "barres": barres},
    }


# ---------- réglages issus du labo (research/calibration-lab, 27/12/2026) ----------
# Réglés sur 2 624 matchs (2024-25, 2025-26), vérifiés sur 611 matchs de 2026-27.
# Le gardien n'apportait rien de mesurable au total ni au vainqueur : retiré.
LABO = {"k": 35, "w": 0.1, "e": 0.6, "dom": 0.04, "b2b": 0.09, "ech": 0.97}
LABO_CORR = {"ml": (1.1038, -0.0298), "wmx": (1.0650, -0.1119),
             "o55": (0.6170, 0.1251), "o65": (0.6188, -0.1503)}
# barres = quarts des matchs 2024-26 : un classement entre matchs, pas une garantie
LABO_BARRES = (0.539, 0.555, 0.574)


def buts_attendus_labo(resultats, home, away, date, saison, b2b_home=False, b2b_away=False):
    """Buts attendus calculés avec les seuls matchs terminés AVANT `date`.
    Renvoie None si la saison précédente manque (collecte incomplète)."""
    prec = saison - 10001
    hist, ligue = {}, {}
    for g in sorted(resultats, key=lambda g: (g["date"], g["id"])):
        if g["date"] >= date:
            continue
        s = g["season"]
        hist.setdefault((s, g["home"]), []).append((g["hs"], g["as"]))
        hist.setdefault((s, g["away"]), []).append((g["as"], g["hs"]))
        x = ligue.setdefault(s, [0, 0])
        x[0] += g["hs"] + g["as"]
        x[1] += 2
    if prec not in ligue:
        return None
    moy_ref = ligue[prec][0] / ligue[prec][1]
    buts, n = ligue.get(saison, [0, 0])
    moy = (buts + moy_ref * 200) / (n + 200)

    def forme(equipe):
        cur = hist.get((saison, equipe), [])
        avant = hist.get((prec, equipe), [])
        out = []
        for i in (0, 1):                          # marqués, encaissés
            base = sum(x[i] for x in avant) / len(avant) if avant else moy
            val = sum(x[i] for x in cur) / len(cur) if cur else base
            val = (val * len(cur) + base * LABO["k"]) / (len(cur) + LABO["k"])
            dix = cur[-10:]
            if dix:
                val = (1 - LABO["w"]) * val + LABO["w"] * sum(x[i] for x in dix) / len(dix)
            out.append(val)
        return out

    stats = {"home": forme(home), "away": forme(away)}
    b2b = {"home": b2b_home, "away": b2b_away}
    lam = {}
    for cote, autre, signe in (("home", "away", 1), ("away", "home", -1)):
        produit = max(0.05, stats[cote][0] / moy) * max(0.05, stats[autre][1] / moy)
        v = moy * produit ** LABO["e"] * LABO["ech"] * (1 + signe * LABO["dom"])
        if b2b[cote]:
            v *= 1 - LABO["b2b"]
        if b2b[autre]:
            v *= 1 + LABO["b2b"] / 2
        lam[cote] = v
    return lam


def corriger_match(m):
    """Ramène les probabilités du modèle vers les fréquences réellement observées."""
    def c(p, nom):
        a, b = LABO_CORR[nom]
        q = max(1e-6, min(1 - 1e-6, p))
        return round(1 / (1 + math.exp(-(a * math.log(q / (1 - q)) + b))), 4)
    dom = c(m["ml"]["home"], "ml")
    m["ml"] = {"home": dom, "away": round(1 - dom, 4)}
    m["wmx"] = {k: c(v, "wmx") for k, v in m["wmx"].items()}
    t = m["total"]
    t["plus55"], t["plus65"] = c(t["plus55"], "o55"), c(t["plus65"], "o65")
    t["barres"] = 1 + sum(t["plus55"] >= x for x in LABO_BARRES)
    return m


def traits_joueur(cur, prec, dix, lam_eq, domicile, defenseur, sv, b2b, adv_b2b):
    """Variables d'avant-match d'un patineur — LA MÊME fonction au labo et sur le site.
    cur / prec : (matchs, buts, passes, tirs) saison en cours / précédente ;
    dix : idem sur les 10 derniers matchs de la saison en cours ;
    lam_eq : buts attendus de son équipe ; sv : % d'arrêts du gardien adverse."""
    ligue = (0.15, 0.26, 1.55)                     # buts, passes, tirs par match
    r, f = [], []
    for i in range(3):
        base = (prec[i + 1] + 20 * ligue[i]) / (prec[0] + 20)
        r.append((cur[i + 1] + 15 * base) / (cur[0] + 15))
        f.append((dix[i + 1] + 8 * r[i]) / (dix[0] + 8))
    g = math.log(r[0] + .02)
    return [1.0, g, math.log(r[1] + .02), math.log(r[2] + .2),
            math.log(f[0] + .02) - g,
            math.log(f[0] + f[1] + .05) - math.log(r[0] + r[1] + .05),
            math.log(f[2] + .2) - math.log(r[2] + .2),
            math.log(lam_eq / 3.05), 1.0 if domicile else 0.0,
            1.0 if defenseur else 0.0, g if defenseur else 0.0,
            min(cur[0] + prec[0], 100) / 100,
            math.log(max(.05, min(.16, 1 - sv)) / .1) if sv else 0.0,
            1.0 if b2b else 0.0, 1.0 if adv_b2b else 0.0]


# ---------- labo 2 (27/12/2026) : modèle joueurs, vainqueur enrichi, combinés ----------
# Appris sur 94 456 performances et 2 624 matchs de 2024-26, jugé sur 2026-27.
# labo 3 : temps de jeu et powerplay ; labo 4 : source NHL Stats REST + EV Winamax alignée sur les seuils
VERSION_MODELE = 4
MODELE_JOUEUR = {
    "buteur": [-1.23577, 0.22542, 0.15559, 0.71905, -0.01861, 0.01654, 0.14766, 0.40917, 0.03745, -0.87872, 0.04129, 0.16619, 0.69301, -0.04059, 0.00568, 0.41714, 1.57395, 0.0837, 0.03269, 0.51154, -0.30123],
    "passeur": [-0.33163, 0.0598, 0.52243, 0.12585, 0.04733, -0.27057, -0.13494, 0.46039, 0.02934, -0.14682, 0.0122, 0.15279, 0.68657, -0.03546, 0.04496, 1.20759, 1.65598, 0.0873, 0.12635, -0.31923, 0.77071, 0.03939, 0.00844, 0.07829, 0.22332, 0.01437, -0.06691],
    "pointeur": [0.26735, 0.17961, 0.41176, 0.39616, 0.02426, -0.17082, -0.0502, 0.51779, 0.03682, -0.59068, -0.07643, 0.16775, 0.81004, -0.04569, 0.03188, 1.02101, 1.78931, 0.10132, 0.10814, -0.22381, 0.85144, 0.07017, 0.01695, -0.00083, 0.19799, 0.03846, -0.08456],
    "doubleButeur": [-3.12772, 0.42779, 0.35279, 0.93959, -0.23095, 0.29866, 0.43364, 0.26863, 0.09152, -0.10998, 0.71961, 0.08589, 0.61314, -0.15612, 0.12358, 0.46682, 1.86233, 0.14224, -0.06358, 0.76195, -0.43221],
    "doublePointeur": [-1.13152, 0.2234, 0.67546, 0.44937, 0.02468, -0.12236, 0.05139, 0.65778, 0.04569, -0.54758, 0.09212, 0.17946, 0.6774, -0.03728, 0.04418, 1.33764, 2.4993, 0.14616, 0.14163, 0.60309, -0.30956],
    "tripleButeur": [-5.54173, 0.51236, 0.32419, 1.14416, -0.56771, 0.84777, 1.10147, 0.14107, 0.05072, -0.39992, 0.6184, 0.41964, 0.15552, -0.2634, 0.25396, 0.71612, 0.96536, 0.23879, 0.02331, -0.14245, -0.58049],
    "triplePointeur": [-2.73063, 0.2396, 0.97977, 0.55049, -0.1948, -0.01191, 0.10227, 0.48741, 0.15356, -0.64935, 0.2545, 0.35164, 0.78029, -0.11842, 0.08183, 1.71694, 2.35874, 0.19928, 0.07328, 1.00511, -0.10383]}
FAMILLE = {"ml": [0.06018, 0.36331, 0.2949, 0.71503, 0.36007, -0.20594],
           "wmx": [-0.26921, 0.36747, 0.67862, 0.53121, 0.14574, -0.16499]}
COMBO_CORR = {(2, 1): (0.9526, 0.1093), (3, 1): (1.1378, 0.3222),
              (2, 2): (0.8367, 0.264), (3, 2): (0.9932, 0.6681)}


def _sigmoide(z):
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def _logit(p):
    p = max(1e-6, min(1 - 1e-6, p))
    return math.log(p / (1 - p))


def sv_gardiens(raw, saison):
    """% d'arrêts lissé (saison en cours + précédente) par gardien."""
    cumul = {}
    for s, lignes in (raw.get("goalies") or {}).items():
        if int(s) not in (saison, saison - 10001):
            continue
        for r in lignes:
            x = cumul.setdefault(r.get("playerId"), [0, 0])
            x[0] += r.get("saves") or 0
            x[1] += r.get("shotsAgainst") or 0
    return {k: (a + 900) / (t + 1000) for k, (a, t) in cumul.items() if t}


def traits_forme(cur, recents):
    """Forme sur les 3, 5 et 20 derniers matchs (labo 4 : prouvée utile pour les
    pointeurs et les passeurs). cur : (matchs, buts, passes, tirs) de la saison ;
    recents : (buts, passes, tirs) match par match, du plus récent au plus ancien."""
    buts, passes, tirs = [(v + 15 * m) / (cur[0] + 15)
                          for v, m in zip(cur[1:4], (0.15, 0.26, 1.55))]
    out = []
    for n in (3, 5, 20):
        d = recents[:n]
        pts = (sum(x[0] + x[1] for x in d) + 4 * (buts + passes)) / (len(d) + 4)
        t = (sum(x[2] for x in d) + 4 * tirs) / (len(d) + 4)
        out += [math.log(pts + .05) - math.log(buts + passes + .05),
                math.log(t + .2) - math.log(tirs + .2)]
    return out


def appliquer_modele(rec, cur, prec, dix, glace, lam_eq, domicile, sv, b2b, adv_b2b, ctx, recents=()):
    """Remplace les probabilités du joueur par celles du modèle appris au labo."""
    x = traits_joueur(cur, prec, dix, lam_eq, domicile, rec.get("pos") == "D", sv, b2b, adv_b2b)
    x = x + traits_glace(glace[0], glace[1], glace[2], rec.get("pos") == "D")
    # les marchés sans variables de forme ont moins de coefficients : zip s'arrête avant
    x = x + traits_forme(cur, list(recents))
    mult = (rec.get("news") or {}).get("mult", 1.0)
    p = {mk: _sigmoide(sum(a * b for a, b in zip(w, x))) * mult for mk, w in MODELE_JOUEUR.items()}
    # cohérence : « 2+ » ne peut pas dépasser « 1+ », ni les buts dépasser les points
    p["pointeur"] = max(p["pointeur"], p["buteur"], p["passeur"])
    p["doubleButeur"] = min(p["doubleButeur"], p["buteur"])
    p["tripleButeur"] = min(p["tripleButeur"], p["doubleButeur"])
    p["doublePointeur"] = max(min(p["doublePointeur"], p["pointeur"]), p["doubleButeur"])
    p["triplePointeur"] = max(min(p["triplePointeur"], p["doublePointeur"]), p["tripleButeur"])
    lam = {mk: -math.log(1 - min(.99, p[mk])) for mk in ("buteur", "passeur", "pointeur")}
    for mk in ("buteur", "passeur", "pointeur"):
        prob = round(p[mk], 4)
        rec[mk].update(prob=prob, score=js_round(100 * prob, 1), lam=round(lam[mk], 3))
    gk = ctx.get("goalieF") or 1.0
    rec["lambda"] = {"g": round(lam["buteur"], 3), "a": round(lam["passeur"], 3),
                     "pts": round(lam["pointeur"], 3)}
    rec["lambdaSansGardien"] = {"g": round(lam["buteur"] / gk, 3), "a": round(lam["passeur"] / gk, 3)}
    for mk, (k, base) in SEUILS_MK.items():
        d = rec[mk]
        prob = round(p[mk], 4)
        score = js_round(100 * prob, 1)
        rel = palier_bareme_rel(score, mk)
        pal = min(rel, palier_abs(score))
        unite = "but" if base == "g" else "point"
        fin = (" Réalisé" + d["why"].split(" Réalisé", 1)[1]) if " Réalisé" in d["why"] else ""
        d.update(prob=prob, score=score, palierRel=rel, palier=pal, etoiles=etoiles(pal),
                 why=f"{k}+ {unite}s dans le match : {pc(prob, 1)}." + fin)
    rec["modele"] = {"gk": round(x[12], 5), "c": {mk: w[12] for mk, w in MODELE_JOUEUR.items()}}


def famille_match(match, raw, home, away, date, saison, sv_dom, sv_ext, b2b_dom, b2b_ext):
    """Vainqueur : ajoute la force (Elo), la part des tirs, les gardiens et le repos."""
    elo, courant = {}, None
    for g in sorted(raw.get("resultats") or [], key=lambda g: (g["date"], g["id"])):
        if g["date"] >= date:
            continue
        if g["season"] != courant:
            courant = g["season"]
            elo = {k: 1500 + (v - 1500) * .65 for k, v in elo.items()}
        h, a = elo.get(g["home"], 1500), elo.get(g["away"], 1500)
        attendu = 1 / (1 + 10 ** (-(h + 40 - a) / 400))
        saut = 8 * math.log(abs(g["hs"] - g["as"]) + 1) * ((g["hs"] > g["as"]) - attendu)
        elo[g["home"]], elo[g["away"]] = h + saut, a - saut
    if courant != saison:
        elo = {k: 1500 + (v - 1500) * .65 for k, v in elo.items()}

    lignes = {FR2ABBR.get(r.get("franchiseName")): r
              for s, v in (raw.get("teamStats") or {}).items() if int(s) == saison for r in v}

    def part_tirs(t):
        r = lignes.get(t) or {}
        n = r.get("gamesPlayed") or 0
        pour, contre = (r.get("shotsForPerGame") or 0) * n, (r.get("shotsAgainstPerGame") or 0) * n
        if not pour or not contre:
            return .5
        return (pour + 300) / (pour + contre + 600)

    commun = [(elo.get(home, 1500) + 40 - elo.get(away, 1500)) / 400,
              (part_tirs(home) - part_tirs(away)) * 10,
              ((sv_dom or .9) - (sv_ext or .9)) * 20, int(b2b_dom) - int(b2b_ext)]

    def note(nom, p, sens):
        x = [1, _logit(p)] + [sens * v for v in commun]
        return round(_sigmoide(sum(a * b for a, b in zip(FAMILLE[nom], x))), 4)

    dom = note("ml", match["ml"]["home"], 1)
    match["ml"] = {"home": dom, "away": round(1 - dom, 4)}
    match["wmx"] = {"home": note("wmx", match["wmx"]["home"], 1),
                    "away": note("wmx", match["wmx"]["away"], -1)}
    return match


def traits_glace(cur, prec, dix, defenseur):
    """Temps de jeu et powerplay — même fonction au labo et sur le site.
    cur / prec : (matchs, minutes de jeu, buts en supériorité) ;
    dix : (matchs, minutes, points en supériorité) des 10 derniers."""
    base_t = (prec[1] + 20 * 15.5) / (prec[0] + 20)
    rt = max(1.0, (cur[1] + 15 * base_t) / (cur[0] + 15))
    base_p = (prec[2] + 20 * .03) / (prec[0] + 20)
    rp = (cur[2] + 15 * base_p) / (cur[0] + 15)
    ft = max(1.0, (dix[1] + 4 * rt) / (dix[0] + 4))
    fp = (dix[2] + 8 * 3 * rp) / (dix[0] + 8)
    lt = math.log(rt / 15.5)
    return [lt, math.log(ft / rt), math.log(rp + .01),
            math.log(fp + .02) - math.log(3 * rp + .02), lt if defenseur else 0.0, lt * lt]


# Marchés « seuils » : 2+ buts / 3+ buts / 2+ points / 3+ points dans le match.
# Barème d'étoiles propre : ces événements sont rares, le barème général des
# marchés simples donnerait ★ à tout le monde.

def cle_nom(n):
    """Clé de tri des noms identique côté client : sans accents, minuscules."""
    return unicodedata.normalize("NFD", str(n)).encode("ascii", "ignore").decode().lower()

SEUILS_MK = {"doubleButeur": (2, "g"), "tripleButeur": (3, "g"),
             "doublePointeur": (2, "pts"), "triplePointeur": (3, "pts")}
BAREMES = {"doubleButeur": [(8, 5), (5, 4), (2.5, 3), (1, 2), (0, 1)],
           "tripleButeur": [(3, 5), (2, 4), (1, 3), (0.5, 2), (0, 1)],
           "doublePointeur": [(35, 5), (25, 4), (15, 3), (8, 2), (0, 1)],
           "triplePointeur": [(12, 5), (8, 4), (4, 3), (2, 2), (0, 1)],
           # chance combinée : le score est la probabilité combinée en % —
           # combiner 2 ou 3 buteurs donne des probabilités bien plus hautes
           # qu'un marché simple, d'où des seuils relevés.
           "doubleChance": [(65, 5), (55, 4), (45, 3), (35, 2), (0, 1)],
           "tripleChance": [(75, 5), (65, 4), (55, 3), (45, 2), (0, 1)],
           # duo/trio « 1,5 buts » : 2+ buts CUMULÉS par le groupe — plus dur
           # que « l'un des n marque », seuils adaptés.
           "duo15": [(40, 5), (30, 4), (22, 3), (14, 2), (0, 1)],
           "trio15": [(50, 5), (40, 4), (30, 3), (20, 2), (0, 1)]}


# ---- étoiles honnêtes : le barème d'un marché classe à l'intérieur du marché,
# il ne doit jamais transformer un événement à 12 % en « 5 étoiles ».
# Plafond ABSOLU : les étoiles suivent la probabilité réelle du pick.
PAL_ABS = [(70, 5), (52, 4), (36, 3), (20, 2), (0, 1)]


def palier_abs(prob_pct):
    for seuil, n in PAL_ABS:
        if prob_pct >= seuil:
            return n
    return 1


def palier_bareme_rel(score, mk):
    """Palier RELATIF du marché (classement interne, non plafonné)."""
    for seuil, n in BAREMES[mk]:
        if score >= seuil:
            return n
    return 1


def palier_bareme(score, mk):
    return min(palier_bareme_rel(score, mk), palier_abs(score))


# ---- auto-calibrage empirique : le moteur lit SES PROPRES résultats vérifiés
# (data/verifs.json, téléchargé depuis le worker par fetch_pronos.py) et
# corrige les probabilités marché par marché :
#   f = (touches observées + 8) / (touches attendues + 8), borné [0.55 ; 1.35].
# Le pseudo-compte 8 évite de surréagir aux petits échantillons ; plus les
# picks vérifiés s'accumulent, plus f converge vers fréquence réelle / modèle.
BASE_SEUIL = {"doubleButeur": 0.030, "tripleButeur": 0.005,
              "doublePointeur": 0.120, "triplePointeur": 0.025}
CALIB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "data", "verifs.json")
_CALIB = None

# Marchés autorisés après validation walk-forward hors échantillon.
# Les autres restent volontairement sur leurs probabilités brutes :
# l'audit du 20/12/2026 ne démontre pas de gain robuste pour eux.
CALIBRATION_APPROUVEE = {"duo", "duo15", "trio"}


def facteurs_calibrage():
    global _CALIB
    if _CALIB is None:
        _CALIB = {}
        try:
            with open(CALIB_FILE, encoding="utf-8") as fh:
                verifs = json.load(fh)
        except Exception:
            verifs = []
        par = {}
        for v in verifs:
            mk = v.get("mk")
            if mk and v.get("prob") is not None and v.get("hit") is not None:
                par.setdefault(mk, []).append(v)
        for mk, ps in par.items():
            if mk not in CALIBRATION_APPROUVEE:
                continue
            touches = sum(1 for v in ps if v["hit"])
            attendues = sum(float(v["prob"]) for v in ps)
            _CALIB[mk] = max(0.55, min(1.35, (touches + 8.0) / (attendues + 8.0)))
    return _CALIB


def calib(mk):
    return facteurs_calibrage().get(mk, 1.0)


# ---- récalibrage de fiabilité (Platt) : le % AFFICHÉ = le % RÉEL ----
# Le facteur linéaire ci-dessus corrige le niveau moyen d'un marché, pas sa
# COURBE : sur 1012 picks vérifiés, un « 80 % » n'était réalisé que 64 % du
# temps, un « 95 % » que 86 %. On ajuste donc a et b tels que
#   P(réussi | logit(p)) = sigmoid(a·logit(p) + b)
# par descente de gradient sur nos propres résultats. a < 1 = le modèle est
# trop sûr de lui ; la correction ramène chaque palier vers son taux réel,
# et les probabilités faibles bougent à peine.
_PLATT = None

def platt_params(mk=None):
    """Calibration Platt isolée par marché, sans mélanger les événements."""
    global _PLATT
    if _PLATT is None:
        grouped = {}
        try:
            with open(CALIB_FILE, encoding="utf-8") as fh:
                for v in json.load(fh):
                    market = v.get("mk")
                    if (market not in CALIBRATION_APPROUVEE
                            or v.get("prob") is None or v.get("hit") is None):
                        continue
                    q = max(1e-4, min(1 - 1e-4, float(v["prob"])))
                    grouped.setdefault(market, []).append(
                        (math.log(q / (1 - q)), 1.0 if v["hit"] else 0.0))
        except Exception:
            grouped = {}
        _PLATT = {}
        for market, rows in grouped.items():
            n = len(rows)
            if n < 60:
                _PLATT[market] = (1.0, 0.0, n)
                continue
            a, b, lr = 1.0, 0.0, 0.03
            for _ in range(2500):
                ga = gb = 0.0
                for x, y in rows:
                    z = max(-30.0, min(30.0, a * x + b))
                    d = 1.0 / (1.0 + math.exp(-z)) - y
                    ga += d * x
                    gb += d
                a -= lr * (ga / n + 0.01 * (a - 1.0))
                b -= lr * (gb / n + 0.01 * b)
                a = max(0.4, min(1.6, a))
                b = max(-2.0, min(2.0, b))
            _PLATT[market] = (a, b, n)
    if mk is None:
        return _PLATT
    return _PLATT.get(mk, (1.0, 0.0, 0))


def recal(p, mk=None):
    """Calibre uniquement les marchés validés hors échantillon."""
    if mk not in CALIBRATION_APPROUVEE:
        return p
    a, b, n = platt_params(mk)
    if n < 60:
        return p
    q = max(1e-4, min(1 - 1e-4, float(p)))
    z = max(-30.0, min(30.0, a * math.log(q / (1 - q)) + b))
    return max(0.0, min(0.995, 1.0 / (1.0 + math.exp(-z))))

def seuils_markets(rec, lam_g, lam_p, log, cap=None):
    """Ajoute les 4 marchés à seuils au dossier joueur (mêmes λ que les
    marchés simples : cohérence garantie entre « 1+ but » et « 2+ buts »)."""
    for mk, (k, base) in SEUILS_MK.items():
        lam = lam_g if base == "g" else lam_p
        # la queue de Poisson surestime les événements rares (les buts d'une
        # équipe se concentrent sur les mêmes matchs) : mélange 50/50 avec le
        # taux réel NHL, puis facteur empirique du marché.
        prob = round(recal((0.5 * poisson_geq(lam, k) + 0.5 * BASE_SEUIL[mk])
                           * calib(mk), mk), 4)
        score = js_round(100 * prob, 1)
        pal_rel = palier_bareme_rel(score, mk)   # classement interne du marché
        pal = min(pal_rel, palier_abs(score))    # étoiles = probabilité réelle
        if cap:
            pal = min(cap, pal)
        deja = n_log = 0
        if log:
            cle = "goals" if base == "g" else "points"
            deja = sum(1 for x in log[:25] if (x.get(cle, 0) or 0) >= k)
            n_log = min(len(log), 25)
        unite = "but" if base == "g" else "point"
        why = f"{k}+ {unite}s dans le match : {pc(prob, 1)} — attendu {dfr(lam, 2)} {unite}s."
        if n_log:
            why += f" Réalisé {deja} fois sur les {n_log} derniers matchs."
        rec[mk] = {"score": score, "prob": prob, "lam": round(lam, 3),
                   "confidence": 0.0, "palier": pal, "palierRel": pal_rel,
                   "etoiles": etoiles(pal),
                   "rank": None, "why": why, "logHit": {"deja": deja, "n": n_log}}


def f1(x):
    return "—" if x is None else f"{x:.1f}".replace(".", ",")


def f2(x):
    return "—" if x is None else f"{x:.2f}".replace(".", ",")


def dfr(x, nd=1):
    """Nombre décimal à la française, sans le point final d'une phrase."""
    return f"{x:.{nd}f}".replace(".", ",")


def pc(x, d=1):
    return "—" if x is None else f"{x*100:.{d}f}".replace(".", ",") + " %"


def milestone(cur, step, span):
    """Proximité d'un palier rond : 1.0 quand il manque 1 unité, 0 au-delà de span."""
    if not cur or cur <= 0:
        return 0.0, None, None
    nxt = (int(cur) // step + 1) * step
    gap = nxt - cur
    if 0 < gap <= span:
        return max(0.0, 1.0 - (gap - 1) / span), nxt, gap
    return 0.0, nxt, gap


def confidence(prob, gp, flags, preseason):
    """Indice 0-100 : 80 % la probabilité réelle du marché, 20 % la fiabilité des données.
    Barème 100 × P^0.55, seuils 88/75/62/50, ce qui donne des paliers lisibles :
      palier 5 = 75 % de chance et plus   |  palier 4 = 55 à 75 %
      palier 3 = 38 à 55 %                |  palier 2 = 22 à 38 %
      palier 1 = moins de 22 %
    Les malus de données (absence, échantillon, back-to-back, présaison) peuvent
    faire descendre d'un palier : c'est voulu."""
    c_rank = 100 * (max(0.0, min(1.0, prob)) ** 0.55)
    c_data = 100.0
    if gp < 20:
        c_data = 42 + 58 * (gp / 20)
    elif gp < 45:
        c_data = 82 + 18 * ((gp - 20) / 25)
    if "absent" in flags:
        c_data *= 0.30
    if "news_doute" in flags:
        c_data *= 0.85
    elif "hors_echantillon" in flags:
        c_data *= 0.90
    if "echantillon" in flags:
        c_data *= 0.88
    if "b2b" in flags:
        c_data *= 0.93
    if preseason:
        c_data *= 0.80
    return 0.80 * c_rank + 0.20 * c_data


def valeur_label(p, conf, rank=None):
    """Étiquette de lecture : SÛR / PROBABLE / VALUE.
    SÛR = tête du marché (top 2) avec un indice solide — le pari le plus sûr.
    VALUE = les 3 derniers matchs sont nettement au-dessus de sa saison (forme
    très remarquée) : le marché le sous-évalue probablement.
    PROBABLE = le cas général. Seuil 70 relatif au rang : la confiance n'a pas
    la même échelle selon les marchés (rare en « buteur », fréquente en « 1+ point »)."""
    if conf and conf >= 70 and rank and rank <= 2:
        return "SUR"
    f3 = p.get("form3") or {}
    if (f3.get("n") or 0) >= 3 and (p.get("gp") or 0) >= 10 and (f3.get("pts") or 0) >= 3:
        saison = (p.get("perGame") or {}).get("pts") or 0
        if saison <= 0 or (f3["pts"] / 3.0) >= 1.5 * saison:
            return "VALUE"
    return "PROBABLE"


# ------------------------------------------------------------- jackpots MyMatch
# Un MyMatch combine plusieurs sélections d'UN match : elles sont liées (si le
# favori gagne largement, ses joueurs ont plus souvent marqué). Multiplier les
# probabilités serait faux : on rejoue le match des milliers de fois et on
# compte les soirées où tout le ticket passe.
# 100 000 sur le serveur ; 20 000 dans le téléphone (analyse instantanée)
NB_SIMULATIONS = 20000 if sys.platform == "emscripten" else 100000


def simuler_jackpots(match, joueurs, tickets, graine, n=NB_SIMULATIONS):
    """Probabilité de chaque ticket (liste de jambes) sur n matchs simulés."""
    alea = random.Random(graine)
    lam = {"home": match["lamHome"], "away": match["lamAway"]}
    seuils, masses = {}, {}
    for cote in ("home", "away"):
        terme = cumul = math.exp(-lam[cote])
        table, pmf = [cumul], [terme]
        for k in range(1, 15):
            terme *= lam[cote] / k
            cumul += terme
            table.append(cumul)
            pmf.append(terme)
        seuils[cote], masses[cote] = table, pmf
    nuls = match["reg"]["draw"]
    prol_dom = ((match["ml"]["home"] - match["reg"]["home"]) / nuls) if nuls > 0 else 0.5
    egalite = sum(h * v for h, v in zip(masses["home"], masses["away"]))
    prol = {"home": egalite * prol_dom, "away": egalite * (1 - prol_dom)}

    def part(p, cote):
        """Part des buts de l'équipe qui redonne exactement la probabilité p sur
        le match entier, but de prolongation compris."""
        p = min(0.93, max(0.0, p))
        bas, haut = 0.0, 1.0
        for _ in range(30):
            q = (bas + haut) / 2
            if 1 - math.exp(-lam[cote] * q) * (1 - prol[cote] * q) < p:
                bas = q
            else:
                haut = q
        return bas

    utiles = {i for t in tickets for leg in t for i in leg.get("pids", [])}
    camps = {}
    for cote in ("home", "away"):
        liste = []
        for i, j in joueurs.items():
            if i not in utiles or j["cote"] != cote:
                continue
            pg, pa = part(j["g"], cote), part(j["a"], cote)
            implique = part(j["pt"], cote) if j.get("pt") else pg + pa * (1 - pg)
            liste.append((i, pg, max(implique, pg)))
        # quelques joueurs ne peuvent pas prendre plus de 92 % des buts de l'équipe
        trop = max(1.0, sum(x[1] for x in liste) / 0.92)
        camps[cote] = [(i, pg / trop, min(0.9, max(0.0, q - pg / trop) / max(0.1, 1 - pg / trop)))
                       for i, pg, q in liste]
    gagnes = [0] * len(tickets)
    for _ in range(n):
        buts = {c: bisect.bisect_left(seuils[c], alea.random()) for c in ("home", "away")}
        if buts["home"] == buts["away"]:              # prolongation : un but de plus
            buts["home" if alea.random() < prol_dom else "away"] += 1
        vainqueur = "home" if buts["home"] > buts["away"] else "away"
        total = buts["home"] + buts["away"]
        g, a = {}, {}
        for cote, liste in camps.items():
            for _but in range(buts[cote]):
                r, buteur = alea.random(), None
                for i, pg, _pa in liste:
                    r -= pg
                    if r < 0:
                        buteur = i
                        g[i] = g.get(i, 0) + 1
                        break
                for i, _pg, pa in liste:
                    if i != buteur and alea.random() < pa:
                        a[i] = a.get(i, 0) + 1
        for t, legs in enumerate(tickets):
            for leg in legs:
                mk = leg["mk"]
                if mk == "ml":
                    ok = vainqueur == leg["cote"]
                elif mk == "total":
                    ok = (total >= 6) == leg["plus"]
                elif mk in ("buteur", "multi"):
                    ok = any(i in g for i in leg["pids"])
                elif mk == "passeur":
                    ok = leg["pids"][0] in a
                else:                                   # pointeur
                    ok = leg["pids"][0] in g or leg["pids"][0] in a
                if not ok:
                    break
            else:
                gagnes[t] += 1
    return [x / n for x in gagnes]


def jackpots(match, players, outs, home, away, graine):
    """Des MyMatch dans le style joué sur Winamax : autant de buteurs et de
    pointeurs (1+ point) qu'on veut, buteur multichance autorisé, les pointeurs
    préférés aux passeurs, et jamais deux fois le même joueur."""
    if not match:
        return []
    ok = [p for p in players if "absent" not in p["flags"] and not p.get("recrue")]
    parid = {p["id"]: p for p in ok}
    fav = "home" if match["ml"]["home"] >= match["ml"]["away"] else "away"
    equipe = {"home": home, "away": away}
    camp = equipe[fav]

    def classes(mk, abbr=None):
        return sorted((p for p in ok if p[mk].get("rank") and (abbr is None or p["abbr"] == abbr)),
                      key=lambda p: -(p[mk]["prob"] or 0))

    def outsiders(mk):
        # les joueurs du favori d'abord : leurs chances montent avec la victoire
        l = [parid[o["id"]] for o in outs.get(mk, []) if o["id"] in parid]
        return sorted(l, key=lambda p: (p["abbr"] != camp, -(p[mk]["prob"] or 0)))

    def construire(recette):
        legs, pris = [], set()
        for mk, choix, outsider in recette:
            if mk == "ml":
                legs.append({"mk": "ml", "cote": fav, "eq": camp, "nom": f"{camp} vainqueur"})
                continue
            if mk == "total":
                if match["total"]["plus55"] >= 0.47:
                    legs.append({"mk": "total", "plus": True, "nom": "Plus de 5,5 buts"})
                continue
            nb = 2 if mk == "multi" else 1
            sel = [p for p in choix if p["id"] not in pris][:nb]
            if len(sel) < nb:
                if outsider:        # pas d'outsider qualifié sur ce marché
                    continue
                return None
            pris.update(p["id"] for p in sel)
            nom = " ou ".join(p["name"] for p in sel)
            legs.append({"mk": mk, "pids": [p["id"] for p in sel], "eq": sel[0]["abbr"],
                         "outsider": outsider,
                         "nom": nom + {"multi": " buteur (multichance)", "buteur": " buteur",
                                       "passeur": " passe décisive", "pointeur": " marque un point"}[mk]})
        return legs

    o_b, o_pt, o_pa = outsiders("buteur"), outsiders("pointeur"), outsiders("passeur")
    autres = [p for p in classes("buteur") if 4 <= p["buteur"]["rank"] <= 10]
    classique = "Un buteur et deux pointeurs d'une même équipe."
    recettes = []
    for cote in ("home", "away"):
        ab = equipe[cote]
        recettes.append(("classique", "Le classique", classique,
                         [("buteur", classes("buteur", ab), False),
                          ("pointeur", classes("pointeur", ab), False),
                          ("pointeur", classes("pointeur", ab), False)]))
    recettes += [
        ("pointeurs", "La rafale de pointeurs", "Quatre pointeurs, les plus sûrs des deux équipes.",
         [("pointeur", classes("pointeur", camp), False), ("pointeur", classes("pointeur", camp), False),
          ("pointeur", classes("pointeur"), False), ("pointeur", classes("pointeur"), False)]),
        ("logique", "Jackpot logique", "Le favori gagne et ses meilleurs joueurs répondent présents.",
         [("ml", None, False), ("multi", classes("buteur", camp), False),
          ("pointeur", classes("pointeur", camp), False),
          ("pointeur", classes("pointeur", camp), False), ("total", None, False)]),
        ("outsiders", "Jackpot outsiders", "Des joueurs hors des favoris, chacun avec un signal chiffré.",
         [("ml", None, False), ("buteur", o_b or autres, True), ("pointeur", o_pt, True),
          ("pointeur", o_pt, True)]),
        ("gros", "Gros jackpot", "Deux buteurs, un multichance et deux pointeurs : rare, très grosse cote.",
         [("ml", None, False), ("total", None, False), ("buteur", classes("buteur", camp), False),
          ("buteur", o_b or autres, True), ("multi", classes("buteur"), False),
          ("pointeur", classes("pointeur", camp), False),
          ("pointeur", classes("pointeur"), False)]),
    ]
    out = []
    for code, titre, note, recette in recettes:
        legs = construire(recette)
        if code == "outsiders" and legs and sum(bool(l.get("outsider")) for l in legs) < 2:
            continue
        if legs and len(legs) >= 3:
            out.append({"code": code, "titre": titre, "note": note, "legs": legs})
    if not out:
        return []
    joueurs = {p["id"]: {"cote": "home" if p["abbr"] == home else "away",
                         "g": p["buteur"]["prob"] or 0.0, "a": p["passeur"]["prob"] or 0.0,
                         "pt": p["pointeur"]["prob"] or 0.0}
               for p in ok}
    probs = simuler_jackpots(match, joueurs, [t["legs"] for t in out], graine)
    for t, prob in zip(out, probs):
        t["prob"] = round(prob, 4)
    # un seul classique : celui de l'équipe qui a la meilleure chance de tout passer
    meilleur = max((t for t in out if t["code"] == "classique"), key=lambda t: t["prob"], default=None)
    return [t for t in out if t["prob"] > 0 and (t["code"] != "classique" or t is meilleur)]


def run(raw):
    """Le moteur, importable : prend le payload brut (format pronos.json),
    rend l'analyse complète (format analyse.json). Utilisé par le serveur,
    par le workflow et par la fonction d'analyse instantanée."""
    ref = raw["refSeason"]
    cur_season = raw["currentSeason"]
    seasons = sorted(raw["skaters"].keys())
    tindex = raw.get("teamIndex", {})

    # ---------- saison active : la courante dès qu'elle a démarré ----------
    cur_games = sum(r.get("gamesPlayed", 0) for r in raw["teamStats"].get(cur_season, [])) // 2
    cur_started = cur_games > 0
    active = cur_season if cur_started else ref

    # ---------- repères de ligue (saison de référence) ----------
    pool = [r for r in raw["skaters"].get(ref, []) if r.get("gamesPlayed", 0) >= 20]
    lg_sh_pct = (sum(r.get("goals", 0) for r in pool) /
                 max(1, sum(r.get("shots", 0) for r in pool)))
    ts = raw["teamStats"].get(ref, [])
    ga_avg = sum(r.get("goalsAgainstPerGame", 0) for r in ts) / max(1, len(ts))
    sa_avg = sum(r.get("shotsAgainstPerGame", 0) for r in ts) / max(1, len(ts))
    gf_avg = sum(r.get("goalsForPerGame", 0) for r in ts) / max(1, len(ts))
    pk_avg = sum(r.get("penaltyKillPct", 0) for r in ts) / max(1, len(ts))

    gsv = [r.get("savePct") for r in raw["goalies"].get(ref, [])
           if r.get("gamesPlayed", 0) >= 15 and r.get("savePct")]
    sv_avg = sum(gsv) / len(gsv) if gsv else 0.900

    # ---------- stats d'équipe par abréviation ----------
    team_by_abbr = {FR2ABBR[r["franchiseName"]]: r
                    for r in ts if r.get("franchiseName") in FR2ABBR}

    # ---------- carrière 5 saisons (base de la régression du % de tir) ----------
    career = {}
    for s in seasons:
        for r in raw["skaters"].get(s, []):
            c = career.setdefault(r["playerId"], {"g": 0, "sh": 0, "gp": 0})
            c["g"] += r.get("goals", 0)
            c["sh"] += r.get("shots", 0)
            c["gp"] += r.get("gamesPlayed", 0)
    for c in career.values():
        c["shPct"] = (c["g"] / c["sh"]) if c["sh"] else None

    # ---------- gardien partant probable ----------
    goalies_ref = {r["playerId"]: r for r in raw["goalies"].get(ref, [])}

    def goalie_of(abbr):
        rec = raw["recentStarters"].get(abbr) or []
        if rec:
            counts = {}
            for x in rec:
                counts[x["playerId"]] = counts.get(x["playerId"], 0) + 1
            pid = max(counts, key=lambda k: (counts[k], k))
            st = goalies_ref.get(pid, {})
            return {"name": next((x["name"] for x in rec if x["playerId"] == pid), None),
                    "playerId": pid, "sv": st.get("savePct"),
                    "gaa": st.get("goalsAgainstAverage"), "gp": st.get("gamesPlayed"),
                    "starts": counts[pid], "ofLast": len(rec),
                    "lastGame": rec[0].get("date"), "lastSv": rec[0].get("savePctg"),
                    "estimated": True}
        best = None
        ros_ids = {gg["id"] for gg in
                   (raw.get("rosters", {}).get(abbr, {}) or {}).get("goalies", [])}
        for gg in raw["goalies"].get(ref, []):
            if gg.get("playerId") in ros_ids or abbr in str(gg.get("teamAbbrevs", "")):
                if best is None or gg.get("gamesPlayed", 0) > best.get("gamesPlayed", 0):
                    best = gg
        if best:
            return {"name": best.get("goalieFullName"), "playerId": best.get("playerId"),
                    "sv": best.get("savePct"), "gaa": best.get("goalsAgainstAverage"),
                    "gp": best.get("gamesPlayed"), "starts": None, "ofLast": None,
                    "lastGame": None, "lastSv": None, "estimated": True}
        return None

    goalies = {a: goalie_of(a) for a in raw["teams"]}

    # tous les gardiens de chaque effectif, avec leurs stats de la saison de référence
    goalie_list = {}
    sv_lisse = sv_gardiens(raw, int(cur_season))
    for abbr, ros in raw["rosters"].items():
        lst = []
        for gg in ros.get("goalies", []):
            st = goalies_ref.get(gg["id"], {})
            lst.append({
                "playerId": gg["id"],
                "name": f"{(gg.get('firstName') or {}).get('default', '')} "
                        f"{(gg.get('lastName') or {}).get('default', '')}".strip(),
                "sv": st.get("savePct"), "gaa": st.get("goalsAgainstAverage"),
                "gp": st.get("gamesPlayed", 0),
                "svm": sv_lisse.get(gg["id"]),
            })
        lst.sort(key=lambda x: -(x["gp"] or 0))
        goalie_list[abbr] = lst

    # ---------- back-to-back : qui joue la veille ----------
    play_dates = {}
    for g in raw["games"] + (raw.get("recentGames") or []):
        for a in (g["away"], g["home"]):
            play_dates.setdefault(a, set()).add(g["date"])

    sk_by_season = {s: {r["playerId"]: r for r in raw["skaters"].get(s, [])} for s in seasons}
    logs = raw["gameLogs"]
    bios = raw.get("bios", {})
    rookies = raw.get("rookies", {})

    games_out = []
    for g in raw["games"]:
        preseason = g["gameType"] != 2
        yest = (date.fromisoformat(g["date"]) - timedelta(days=1)).isoformat()

        ctx = {}
        for side, abbr in (("away", g["away"]), ("home", g["home"])):
            opp = g["home"] if side == "away" else g["away"]
            st_opp = team_by_abbr.get(opp, {})
            gg = goalies.get(opp)
            sv = (gg or {}).get("sv")
            # part des tirs que le gardien adverse laisse passer, relative à la ligue
            goalie_f = clamp((1 - sv) / (1 - sv_avg), 0.5, 1.8) if sv else 1.0
            ctx[side] = {
                "abbr": abbr, "opp": opp, "date": g["date"],
                "nameFr": (tindex.get(abbr) or {}).get("nameFr") or abbr,
                "oppNameFr": (tindex.get(opp) or {}).get("nameFr") or opp,
                "oppGa": st_opp.get("goalsAgainstPerGame"),
                "oppSa": st_opp.get("shotsAgainstPerGame"),
                "defF": clamp(st_opp.get("goalsAgainstPerGame", ga_avg) / ga_avg, 0.7, 1.5),
                "shotsAggF": clamp(st_opp.get("shotsAgainstPerGame", sa_avg) / sa_avg, 0.7, 1.5),
                "offF": clamp(gf_avg / max(0.5, st_opp.get("goalsForPerGame", gf_avg)), 0.7, 1.4),
                "pkF": clamp(pk_avg / max(50.0, st_opp.get("penaltyKillPct") or pk_avg), 0.85, 1.25),
                "pkPct": st_opp.get("penaltyKillPct"), "ppPct": st_opp.get("powerPlayPct"),
                "goalieF": goalie_f, "goalie": gg,
                "b2b": yest in play_dates.get(abbr, set()),
                "news": news_par_abbr(raw).get(abbr) or {},
            }

        # compos officielles (si publiées) : les rayés sont marqués absents
        # et le gardien partant officiel remplace l'estimation
        ov = (raw.get("overrides") or {}).get(str(g["id"])) or {}
        absents_ov = {str(x) for x in (ov.get("absents") or [])}
        ov_goalies = ov.get("goalies") or {}
        for side in ("away", "home"):
            pid = ov_goalies.get(side)
            if not pid:
                continue
            gg = next((x for x in goalie_list.get(ctx[side]["abbr"], [])
                       if x["playerId"] == pid and x.get("sv")), None)
            if gg:
                # ctx[opp] porte le gardien que les joueurs de `opp` affrontent,
                # c'est-à-dire le gardien de `side` — l'override s'écrit donc là.
                opp = "home" if side == "away" else "away"
                ctx[opp]["goalie"] = {
                    "name": gg["name"], "playerId": gg["playerId"], "sv": gg["sv"],
                    "gaa": gg.get("gaa"), "gp": gg.get("gp"), "starts": None,
                    "ofLast": None, "lastGame": None, "lastSv": None,
                    "estimated": False}
                ctx[opp]["goalieF"] = clamp((1 - gg["sv"]) / (1 - sv_avg), 0.5, 1.8)

        # gardien annoncé mais pas encore officiel : meilleure estimation que les
        # 4 derniers matchs, sans être présenté comme confirmé
        probables = ((raw.get("probables") or {}).get(str(g["id"])) or {})
        for side in ("away", "home"):
            pid = probables.get(side)
            if not pid or ov_goalies.get(side):
                continue
            gg = next((x for x in goalie_list.get(ctx[side]["abbr"], [])
                       if x["playerId"] == pid and x.get("sv")), None)
            if gg:
                opp = "home" if side == "away" else "away"
                ctx[opp]["goalie"] = {
                    "name": gg["name"], "playerId": gg["playerId"], "sv": gg["sv"],
                    "gaa": gg.get("gaa"), "gp": gg.get("gp"), "starts": None,
                    "ofLast": None, "lastGame": None, "lastSv": None,
                    "estimated": True, "annonce": True}
                ctx[opp]["goalieF"] = clamp((1 - gg["sv"]) / (1 - sv_avg), 0.5, 1.8)

        saison = int(g.get("season") or cur_season)
        calibre = buts_attendus_labo(raw.get("resultats") or [], g["home"], g["away"], g["date"],
                                     saison, ctx["home"]["b2b"], ctx["away"]["b2b"])
        arrets = sv_gardiens(raw, saison)
        sv_face = {s: arrets.get((ctx[s]["goalie"] or {}).get("playerId")) for s in ("away", "home")}
        totaux = {int(s): v for s, v in sk_by_season.items()}

        def volumes(s, pid):
            r = totaux.get(s, {}).get(pid) or {}
            return tuple(r.get(k) or 0 for k in ("gamesPlayed", "goals", "assists", "shots"))

        def temps(s, pid):
            """(matchs, minutes, buts en supériorité) ; neutre si le temps de jeu manque."""
            r = totaux.get(s, {}).get(pid) or {}
            n, t = r.get("gamesPlayed") or 0, toi_sec(r.get("timeOnIcePerGame"))
            return (n, n * t / 60, r.get("ppGoals") or 0) if n and t else (0, 0.0, 0)

        players = []
        for side in ("away", "home"):
            ab = ctx[side]["abbr"]
            ros = raw["rosters"].get(ab, {})
            for grp in ("forwards", "defensemen"):
                for p in ros.get(grp, []):
                    rec = player_record(p, ctx[side], sk_by_season, logs.get(str(p["id"]), []),
                                        active, ref, career, lg_sh_pct, bios, rookies, preseason)
                    if rec and calibre and not preseason and not rec.get("recrue"):
                        cur, prec = volumes(saison, p["id"]), volumes(saison - 10001, p["id"])
                        dix = (logs.get(str(p["id"]), [])[:10] if int(ref) == saison else [])
                        joues = [x for x in dix if toi_sec(x.get("toi"))]
                        glace = (temps(saison, p["id"]), temps(saison - 10001, p["id"]),
                                 (len(joues), sum(toi_sec(x["toi"]) for x in joues) / 60,
                                  sum(x.get("powerPlayPoints") or 0 for x in joues)))
                        recents = [tuple(x.get(k) or 0 for k in ("goals", "assists", "shots"))
                                   for x in (logs.get(str(p["id"]), [])[:20] if int(ref) == saison else [])]
                        dix = (len(dix),) + tuple(sum(x.get(k) or 0 for x in dix)
                                                  for k in ("goals", "assists", "shots"))
                        adv = "home" if side == "away" else "away"
                        if cur[0] or prec[0]:
                            appliquer_modele(rec, cur, prec, dix, glace, calibre[side], side == "home",
                                             sv_face[side], ctx[side]["b2b"], ctx[adv]["b2b"], ctx[side],
                                             recents)
                    if rec:
                        if str(p["id"]) in absents_ov and "absent" not in rec["flags"]:
                            rec["flags"].append("absent")
                            rec["flags"].append("raye_compo")
                        players.append(rec)

        for mk in ("buteur", "passeur", "pointeur"):
            # 1er temps : indice de confiance. λ = 0 (aucun but ni passe de toute la
            # saison) -> non classé, comme côté client.
            for p in players:
                if p.get("recrue"):
                    pass                      # indice déjà fixé et plafonné par rookie_record
                elif p[mk]["score"] > 0:
                    p[mk]["confidence"] = js_round(
                        confidence(p[mk]["prob"], p["gp"], p["flags"], preseason), 1)
                    p[mk]["palier"] = palier(p[mk]["confidence"])
                else:
                    p[mk]["confidence"] = 0.0
                    p[mk]["palier"] = 1
                p[mk]["etoiles"] = etoiles(p[mk]["palier"])
            # 2e temps : le rang suit la confiance affichée, puis le score AFFICHÉ (arrondi),
            # puis le nom — exactement le même départage que le recalcul côté client.
            ranked = sorted((p for p in players if p[mk]["score"] > 0),
                            key=lambda p: (-p[mk]["confidence"], -p[mk]["score"], cle_nom(p["name"])))
            for i, p in enumerate(ranked):
                p[mk]["rank"] = i + 1
            for p in players:
                p[mk]["valeur"] = valeur_label(p, p[mk]["confidence"], p[mk]["rank"])

        for mk in SEUILS_MK:
            # indice affiché = même formule que les marchés simples ; le palier,
            # lui, vient du barème propre au marché (BAREMES)
            for p in players:
                if p.get("recrue"):
                    pass                       # indice déjà fixé par rookie_record
                elif p[mk]["score"] > 0:
                    p[mk]["confidence"] = js_round(
                        confidence(p[mk]["prob"], p["gp"], p["flags"], preseason), 1)
            ranked = sorted((p for p in players if p[mk]["score"] > 0),
                            key=lambda p: (-p[mk]["score"], cle_nom(p["name"])))
            for i, p in enumerate(ranked):
                p[mk]["rank"] = i + 1
            for p in players:
                p[mk]["valeur"] = valeur_label(p, p[mk]["confidence"] or 0.0, p[mk]["rank"])

        # ---------- outsiders : de la valeur réelle hors des favoris ----------
        # Un outsider = hors du top 3, mais classé (rang 4-12), indice solide (>= 45)
        # et AU MOINS un signal chiffré : forme, adversaire qui lui réussit,
        # régression favorable, palier de carrière. Sans signal, pas d'outsider.
        MK_FR = {"passeur": "passeur", "doubleButeur": "2+ buts", "tripleButeur": "3+ buts",
                 "doublePointeur": "2+ points", "triplePointeur": "3+ points"}

        def _outsiders(mkt=None):
            """mkt=None → mixte (le meilleur marché du joueur) ; sinon marché imposé.
            Marchés à seuils (2+/3+) : événements rares → indice plancher plus
            bas (30) mais au moins 2 étoiles au barème du marché."""
            est_seuil = mkt in SEUILS_MK
            min_conf, need_pal = (40, 1)
            if est_seuil:
                min_conf, need_pal = (20 if mkt == "tripleButeur" else 28), 2
            top3 = {p["id"] for m2 in ((mkt,) if mkt else ("buteur", "pointeur", "passeur"))
                    for p in players if p[m2]["rank"] and p[m2]["rank"] <= 3}
            out = []
            for p in players:
                if p["id"] in top3 or "absent" in p["flags"] or p.get("recrue"):
                    continue
                mk = mkt or ("pointeur" if (p["pointeur"]["confidence"] or 0) >=
                             (p["buteur"]["confidence"] or 0) else "buteur")
                conf = p[mk]["confidence"] or 0
                if conf < min_conf or not p[mk]["rank"] or not (4 <= p[mk]["rank"] <= 15):
                    continue
                if est_seuil and (p[mk].get("palierRel") or 1) < need_pal:
                    continue
                bits = []
                f5 = p["form"] or {}
                if (f5.get("n") or 0) >= 3 and (f5.get("pts") or 0) >= max(0.6, (p["perGame"]["pts"] or 0) * 1.25):
                    bits.append(f"forme forte ({f2(f5['pts'])} pts/match sur ses {f5['n']} derniers, "
                                f"saison {f2(p['perGame']['pts'])})")
                h = p["h2h"] or {}
                if (h.get("n") or 0) >= 3 and (h.get("pts") or 0) >= max(0.5, (p["perGame"]["pts"] or 0) * 1.2):
                    bits.append(f"réussit contre {p['opp']} ({f2(h['pts'])} pts/match sur {h['n']} matchs)")
                if (p.get("regressionRisk") or 0) < -6 and p["raw"].get("expShPct"):
                    bits.append(f"% de tir froid ({pc(p['raw']['shPct'])}) sous son attendu "
                                f"({pc(p['raw']['expShPct'])}) : la remontée joue pour lui")
                if "en_hausse" in p["flags"]:
                    bits.append("en hausse nette sur 5 matchs")
                ms = (p["milestones"] or {}).get("pts") or {}
                if ms.get("gap") and ms["gap"] <= 3 and (ms.get("next") or 0) >= 100:
                    bits.append(f"à {ms['gap']} points de {ms['next']} en carrière : il va les chercher")
                if est_seuil:
                    lh = p[mk].get("logHit") or {}
                    kk, base = SEUILS_MK[mk]
                    if (lh.get("deja") or 0) >= 2 and lh.get("n"):
                        bits.append("a déjà signé " + str(kk) + "+ "
                                    + ("buts" if base == "g" else "points")
                                    + " " + str(lh["deja"]) + " fois sur ses "
                                    + str(lh["n"]) + " derniers matchs")
                if not bits:
                    continue
                # biais du vainqueur : un outsider est CHOISI sur des signaux
                # récents (forme, h2h) qui régressent vers la moyenne → le
                # facteur empirique « outsider » s'applique en plus du marché.
                g_out = max(0.6, min(1.3, calib("outsider" + mk[0].upper() + mk[1:])
                                     / max(calib(mk), 1e-9)))
                if p.get("modele"):
                    g_out = 1.0
                prob_o = round((p[mk]["prob"] or 0.0) * g_out, 4)
                conf_o = js_round(conf * g_out ** 0.55, 1)
                pal_o = (palier_bareme(prob_o * 100, mk) if mk in SEUILS_MK
                         else palier(conf_o))
                if p.get("recrue"):
                    pal_o = min(pal_o, 2)
                out.append({"id": p["id"], "name": p["name"], "abbr": p["abbr"],
                            "mk": MK_FR.get(mk, mk), "rank": p[mk]["rank"],
                            "prob": prob_o, "confidence": conf_o,
                            "palier": pal_o, "etoiles": etoiles(pal_o),
                            "valeur": p[mk].get("valeur") or "PROBABLE",
                            "why": " ; ".join(bits[:2]) + "."})
            out.sort(key=lambda x: -x["confidence"])
            retenus = []
            if out:
                retenus.append(out[0])
                reste = [x for x in out[1:] if x["abbr"] != retenus[0]["abbr"]]
                autre = reste[0] if reste else (out[1] if len(out) > 1 else None)
                if autre and autre["confidence"] >= retenus[0]["confidence"] - 10:
                    retenus.append(autre)
            return retenus

        retenus = _outsiders()
        outs_buteur = _outsiders("buteur")
        outs_pointeur = _outsiders("pointeur")
        outs_passeur = _outsiders("passeur")
        outs_2b = _outsiders("doubleButeur")
        outs_3b = _outsiders("tripleButeur")
        outs_2p = _outsiders("doublePointeur")
        outs_3p = _outsiders("triplePointeur")

        # ---------- double / triple chance buteur : top 2 ou 3 de l'équipe ----------
        # Le pari passe si L'UN des joueurs marque. P(aucun ne marque) =
        # produit des (1 - p) individuels → probabilité combinée exacte.
        def _combo(side_abbr, n, mk_key, k=1):
            # side_abbr=None → MIXTE : les n meilleurs buteurs du match, peu
            # importe l'équipe (« l'un des n marque » se fiche du maillot).
            sel = sorted([p for p in players
                          if (side_abbr is None or p["abbr"] == side_abbr)
                          and "absent" not in p["flags"] and p["buteur"]["rank"]],
                         key=lambda p: p["buteur"]["rank"])[:n]
            if len(sel) < n:
                return None
            if k == 1:
                p_aucun = 1.0
                for p in sel:
                    p_aucun *= 1.0 - (p["buteur"]["prob"] or 0.0)
                # les buts des coéquipiers sont corrélés (mêmes lignes, mêmes
                # supériorités, même match) : l'indépendance surestime l'union.
                prob = (1.0 - p_aucun) * (0.95 if n == 2 else 0.88)
            else:
                # duo/trio « 1,5 buts » : les buts des n joueurs se somment
                # (loi de Poisson), le pari passe dès 2 buts cumulés.
                # λ minoré + décote queue : les soirées sans but existent.
                lam = sum(p["buteur"]["lam"] or 0.0 for p in sel) * 0.85
                prob = poisson_geq(lam, k) * 0.75
            if all(p.get("modele") for p in sel):
                a, b = COMBO_CORR[(n, k)]
                prob = round(_sigmoide(a * _logit(prob) + b), 4)
            else:
                prob = round(recal(prob * calib({"doubleChance": "duo",
                                                 "tripleChance": "trio"}.get(mk_key, mk_key)),
                              {"doubleChance": "duo", "tripleChance": "trio"}.get(mk_key, mk_key)), 4)
            pc100 = prob * 100.0
            pal = palier_bareme(pc100, mk_key)
            conf = js_round(0.6 * sum(p["buteur"]["confidence"] or 0 for p in sel) / n
                            + 0.4 * pc100, 1)
            val = ("VALUE" if any(p["buteur"].get("valeur") == "VALUE" for p in sel)
                   else ("SUR" if conf >= 65 else "PROBABLE"))
            return {"prob": prob, "palier": pal, "etoiles": etoiles(pal),
                    "confidence": conf, "valeur": val,
                    "members": [{"id": p["id"], "name": p["name"], "abbr": p["abbr"],
                                 "prob": p["buteur"]["prob"],
                                 "confidence": p["buteur"]["confidence"],
                                 "palier": p["buteur"]["palier"]} for p in sel]}

        combos = {side: {"double": _combo(g[side], 2, "doubleChance"),
                         "triple": _combo(g[side], 3, "tripleChance"),
                         "duo15": _combo(g[side], 2, "duo15", k=2),
                         "trio15": _combo(g[side], 3, "trio15", k=2)}
                  for side in ("away", "home")}
        combos["mixte"] = {"double": _combo(None, 2, "doubleChance"),
                           "triple": _combo(None, 3, "tripleChance"),
                           "duo15": _combo(None, 2, "duo15", k=2),
                           "trio15": _combo(None, 3, "trio15", k=2)}

        # ---------- match piège : le favori net joue dans de mauvaises conditions ----------
        lam_tot = {sd: sum(p["buteur"]["lam"] or 0.0 for p in players
                           if p["abbr"] == g[sd]) for sd in ("away", "home")}
        fav = "away" if lam_tot["away"] >= lam_tot["home"] else "home"
        ecart = (abs(lam_tot["away"] - lam_tot["home"])
                 / max(lam_tot["away"], lam_tot["home"], 1e-9))
        piege = None
        if ecart >= 0.15:
            risques = []
            if ctx[fav]["b2b"]:
                risques.append("back-to-back")
            tops = [p["name"] for p in players
                    if p["abbr"] == g[fav] and "absent" in p["flags"]
                    and (p["buteur"].get("rank") or 99) <= 3]
            if tops:
                risques.append("sans " + " ni ".join(t.split()[-1] for t in tops[:2]))
            gkf = (ctx[fav].get("goalie") or {}).get("sv") or 0.0
            gko = (ctx["home" if fav == "away" else "away"].get("goalie") or {}).get("sv") or 0.0
            if gkf and gko and gkf < gko - 0.015:
                risques.append("gardien en dedans")
            if risques:
                piege = g[fav] + " favori mais " + " · ".join(risques)

        # ---------- vainqueur et total de buts ----------
        lam_eq = {}
        for side, autre in (("home", "away"), ("away", "home")):
            if calibre:
                lam = calibre[side]
            else:                               # collecte sans résultats : ancien calcul
                att = _forme_equipe(raw, g[side], ref, cur_season, "goalsForPerGame", ga_avg)
                dfs = _forme_equipe(raw, g[autre], ref, cur_season, "goalsAgainstPerGame", ga_avg)
                lam = att * dfs / ga_avg
                # gardien adverse : effet amorti (la défense en contient déjà une partie)
                lam *= clamp(ctx[side]["goalieF"] ** 0.5, 0.85, 1.18)
                lam *= 1.04 if side == "home" else 0.96
                if ctx[side]["b2b"]:
                    lam *= 0.94
                if ctx[autre]["b2b"]:
                    lam *= 1.03
            cadres = sorted((p for p in players if p["abbr"] == g[side]),
                            key=lambda p: -(p["perGame"]["pts"] or 0))[:6]
            lam *= 1 - 0.03 * sum(1 for p in cadres if "absent" in p["flags"])
            lam_eq[side] = max(1.2, min(5.5, lam))
        match = modele_match(lam_eq["home"], lam_eq["away"])
        if calibre:
            # le gardien d'une équipe est celui que les joueurs adverses affrontent
            match = famille_match(corriger_match(match), raw, g["home"], g["away"], g["date"],
                                  saison, sv_face["away"], sv_face["home"],
                                  ctx["home"]["b2b"], ctx["away"]["b2b"])

        jp = jackpots(match, players, {"buteur": outs_buteur, "pointeur": outs_pointeur,
                                       "passeur": outs_passeur}, g["home"], g["away"], g["id"])

        games_out.append({
            "match": match, "jackpots": jp,
            "id": g["id"], "date": g["date"], "startUtc": g["startUtc"],
            "gameType": g["gameType"], "preseason": preseason,
            "away": g["away"], "home": g["home"],
            "awayNameFr": ctx["away"]["nameFr"], "homeNameFr": ctx["home"]["nameFr"],
            "venue": g.get("venue"), "ctx": ctx, "players": players, "piege": piege,
            "compo": g.get("compo"), "outsiders": retenus,
            "outsidersButeur": outs_buteur, "outsidersPointeur": outs_pointeur,
            "outsidersPasseur": outs_passeur,
            "outsidersDoubleButeur": outs_2b, "outsidersTripleButeur": outs_3b,
            "outsidersDoublePointeur": outs_2p, "outsidersTriplePointeur": outs_3p,
            "combos": combos,
        })

    # ---------- Winamax : association stricte match / joueur / marché / sélection ----------
    wx = raw.get("winamaxOdds") or {}
    wx_matches, wx_rows = wx.get("matches") or [], wx.get("outcomes") or []
    def wx_norm(v):
        import unicodedata as _ud, re as _re
        return _re.sub(r"[^a-z0-9 ]", " ", _ud.normalize("NFKD", str(v or "")).encode("ascii","ignore").decode().lower()).strip()
    def wx_short_match(short, full):
        a, b = wx_norm(short).split(), wx_norm(full).split()
        return bool(a and b and a[-1] == b[-1] and (len(a[0]) == 1 and b[0].startswith(a[0]) or a[0] == b[0]))
    wx_abbr = {wx_norm(name): ab for name, ab in FR2ABBR.items()}
    wx_by_pair = {}
    for wm in wx_matches:
        titre = str(wm.get("title") or "").split(" - ")
        dom = wm.get("home") or (titre[0] if len(titre) == 2 else None)
        ext = wm.get("away") or (titre[1] if len(titre) == 2 else None)
        h, a = wx_abbr.get(wx_norm(dom)), wx_abbr.get(wx_norm(ext))
        if h and a: wx_by_pair.setdefault((h,a), []).append((wm.get("start_ts"), str(wm.get("match_id"))))
    wx_by_id = {}
    for row in wx_rows:
        wx_by_id.setdefault(str(row.get("match_id")), []).append(row)
    def wx_price(row, prob, source_market=None):
        odd = row.get("odds")
        if not isinstance(odd,(int,float)) or isinstance(odd,bool) or odd <= 1 or prob is None:
            return {**row, "modelProbability": None if prob is None else round(prob,5),
                    "impliedProbability": (round(1/odd,5) if isinstance(odd,(int,float)) and odd>1 else None)}
        imp = 1/float(odd)
        ev = prob*float(odd)-1
        edge = prob-imp
        fair = 1/prob if prob > 0 else None
        # A huge model/market disagreement is a review alert, not proof of a typo.
        # A long price is normal when the model probability is correspondingly low.
        anomaly = bool(prob >= 0.10 and fair and float(odd) >= fair * 3.0
                       and edge >= 0.15 and ev >= 1.0)
        # One-sided Winamax quote: raw implied probability, not de-vigged.
        return {**row, "modelProbability":round(prob,5), "impliedProbability":round(imp,5),
                "fairOdds":round(fair,3) if fair else None,
                "edge":round(edge,5), "expectedValue":round(ev,5),
                "value":bool(ev >= 0.05 and edge >= 0.02),
                "oddsAnomaly":anomaly,
                "oddsAlert":"ÉCART EXTRÊME — cote à vérifier" if anomaly else None,
                "sourceMarket":source_market or row.get("market")}
    def wx_short_match(short, full):
        a, b = wx_norm(short).split(), wx_norm(full).split()
        return bool(a and b and a[-1] == b[-1]
                    and ((len(a[0]) == 1 and b[0].startswith(a[0])) or a[0] == b[0]))

    for game in games_out:
        # même affiche ET coup d'envoi à moins de 12 h : jamais les cotes d'un autre soir
        debut = datetime.fromisoformat(game["startUtc"].replace("Z", "+00:00")).timestamp()
        mid = next((m for ts, m in wx_by_pair.get((game["home"],game["away"]), [])
                    if not ts or abs(ts - debut) < 43200), None)
        if not mid: continue
        rows = wx_by_id.get(mid, [])
        game["winamaxMatchId"] = mid
        # Le libellé Winamax peut être abrégé (initiale + nom). On ne rattache
        # une cote que si cette forme désigne un seul joueur du match.
        def wx_resolve_player(label):
            # Les lignes combinées (A + B / A ou B) ne sont jamais des joueurs individuels.
            raw_label = str(label or "").strip()
            if re.search(r"\s+(?:ou|et)\s+|\s*\+\s*", raw_label, flags=re.I):
                return None
            hits = [p for p in game["players"] if wx_short_match(raw_label, p.get("name",""))]
            if len(hits) == 1:
                return hits[0]
            # Certains libellés Winamax n'exposent que le nom de famille.
            # Accepté uniquement si ce nom désigne un seul joueur dans ce match.
            parts = wx_norm(raw_label).split()
            if len(parts) == 1:
                surname_hits = [p for p in game["players"]
                                if wx_norm(p.get("name","")).split()
                                and wx_norm(p.get("name","")).split()[-1] == parts[0]]
                if len(surname_hits) == 1:
                    return surname_hits[0]
            return None
        for player in game["players"]:
            pr = [r for r in rows if wx_resolve_player(r.get("player")) is player
                  and isinstance(r.get("odds"), (int, float)) and not isinstance(r.get("odds"), bool)
                  and r.get("odds") > 1 and r.get("available") is not False]
            enriched = []
            lm = player.get("lambda") or {}
            for row in pr:
                target = row.get("target")
                prob = None
                if target == "Buteur": prob = player.get("buteur",{}).get("prob",0)
                elif target == "1 passe ou plus": prob = player.get("passeur",{}).get("prob",0)
                elif target == "1 point ou plus": prob = player.get("pointeur",{}).get("prob",0)
                elif target in ("2 buts ou plus","3 buts ou plus","2 passes ou plus","3 passes ou plus","2 points ou plus","3 points ou plus"):
                    prob = probabilite_seuil_winamax(player, target)
                elif target in ("1er tiers-temps - Buteur","2e tiers-temps - Buteur","3e tiers-temps - Buteur"):
                    prob = 1-math.exp(-max(0,lm.get("g") or 0)/3)
                elif target == "Buteur et son equipe gagne":
                    team_side = "home" if player.get("abbr")==game["home"] else "away"
                    prob = player.get("buteur",{}).get("prob",0) * (game.get("match",{}).get("ml",{}).get(team_side,0))
                enriched.append(wx_price(row,prob))
            player["winamaxOdds"] = enriched
            grouped = {}
            for price in enriched:
                grouped.setdefault(price["target"], []).append(price)
            # Une seule cote par joueur/marché : en cas de doublon, aucune
            # association automatique n'est autorisée.
            player["winamaxByMarket"] = {
                target: prices[0] for target, prices in grouped.items() if len(prices) == 1
            }
        # Marchés combinés : rattachement par initiale + nom, puis calcul de la probabilité.
        def resolve_short(name):
            return wx_resolve_player(name)
        for side in ("home","away"):
            cbset=game.get("combos",{}).get(side,{})
            for key, target in (("double","Double chance buteur"),("triple","Triple chance buteur"),
                                ("duo15","Duo buteurs"),("trio15","Trio buteurs")):
                cb=cbset.get(key)
                if not cb or not cb.get("members"): continue
                members=cb["members"]
                matched=[]
                for m in members:
                    hit=resolve_short(m.get("name",""))
                    if hit: matched.append(hit)
                if len(matched)!=len(members): continue
                wanted={wx_norm(p["name"]) for p in matched}
                candidates=[]
                for row in rows:
                    odd=row.get("odds")
                    if (row.get("target")!=target or not isinstance(odd,(int,float))
                            or isinstance(odd,bool) or odd<=1 or row.get("available") is False):
                        continue
                    raw_names=re.split(r"\s+(?:ou|et)\s+|\s*\+\s*",str(row.get("player") or ""),flags=re.I)
                    found=[resolve_short(n.strip()) for n in raw_names if n.strip()]
                    if len(found)==len(members) and all(found) and {wx_norm(p["name"]) for p in found}==wanted:
                        candidates.append(row)
                for row in candidates:
                    prob=None
                    if target in ("Double chance buteur","Triple chance buteur"):
                        ps=[p.get("buteur",{}).get("prob",0) for p in matched]
                        prob=1-math.prod(1-x for x in ps)
                    elif target in ("Duo buteurs","Trio buteurs"):
                        sel=wx_norm(row.get("selection"))
                        threshold=2 if "1 5" in sel else 3 if "2 5" in sel else 4 if "3 5" in sel else None
                        if threshold:
                            lam=sum((p.get("lambda") or {}).get("g") or 0 for p in matched)
                            prob=poisson_geq(lam,threshold)
                    elif target=="Chaque joueur marque":
                        prob=math.prod(p.get("buteur",{}).get("prob",0) for p in matched)
                    cb.setdefault("winamaxOdds",[]).append(wx_price(row,prob))
        # La liste complète par match reste consultable même si une sélection n'est pas dans un pick.
        # Enrichir les tickets MyMatch avec les prix exacts de chaque jambe.
        # Les jambes ML/total restent non vérifiées tant que leurs marchés ne sont
        # pas présents dans le catalogue Winamax collecté.
        by_player_id = {str(p.get("id")): p for p in game["players"]}
        for ticket in game.get("jackpots") or []:
            prices = []
            for leg in ticket.get("legs") or []:
                ids = [str(x) for x in leg.get("pids") or []]
                members = [by_player_id.get(x) for x in ids]
                target = {"buteur": "Buteur", "pointeur": "1 point ou plus",
                          "passeur": "1 passe ou plus", "multi": "Double chance buteur"}.get(leg.get("mk"))
                candidates = []
                if target and members and all(members):
                    if len(members) == 1:
                        row = (members[0].get("winamaxByMarket") or {}).get(target)
                        if row and row.get("odds") and row.get("available") is not False:
                            candidates = [row]
                    elif target == "Double chance buteur":
                        for row in rows:
                            if (row.get("target") != target or not isinstance(row.get("odds"), (int, float))
                                    or isinstance(row.get("odds"), bool) or row.get("odds") <= 1
                                    or row.get("available") is False):
                                continue
                            parts = re.split(r"\s+(?:ou|et)\s+|\s*\+\s*", str(row.get("player") or ""), flags=re.I)
                            found = [resolve_short(x.strip()) for x in parts if x.strip()]
                            if len(found) == len(members) and all(found) and {
                                    str(p.get("id")) for p in found} == set(ids):
                                candidates.append(row)
                price = candidates[0] if len(candidates) == 1 else None
                leg["winamaxOdds"] = [price] if price else []
                leg["winamaxOdd"] = price.get("odds") if price else None
                leg["oddsVerified"] = bool(price)
                if price:
                    prices.append(float(price["odds"]))
            complete = bool(ticket.get("legs")) and all(
                leg.get("oddsVerified") and leg.get("winamaxOdd") for leg in ticket["legs"])
            ticket["oddsComplete"] = complete
            ticket["coteWinamax"] = round(math.prod(prices), 4) if complete else None

        game["winamaxOddsCount"] = len(rows)
        # Keep the complete raw match catalogue, including markets without a
        # compatible model probability, for exact display and later calibration.
        game["winamaxMarkets"] = rows

    out = {
        "generatedUtc": raw["generatedUtc"],
        "modelVersion": VERSION_MODELE,
        "refSeason": ref, "activeSeason": active, "currentSeasonStarted": cur_started,
        "league": {"savePctAvg": round(sv_avg, 4), "shootingPctAvg": round(lg_sh_pct, 4),
                   "gaPerGame": round(ga_avg, 2), "shotsAgainst": round(sa_avg, 1),
                   "gfPerGame": round(gf_avg, 2), "pkPctAvg": round(pk_avg, 2)},
        "teams": tindex, "goalies": goalies, "goalieList": goalie_list,
        "games": games_out, "paliers": PALIERS, "baremes": BAREMES,
        "palAbs": PAL_ABS, "calib": facteurs_calibrage(),
        "platt": {mk: {"a": round(v[0], 4), "b": round(v[1], 4), "n": v[2]}
                  for mk, v in platt_params().items()},
    }
    return out


def main():
    t0 = time.time()
    with open(os.path.join(DATA, "pronos.json"), encoding="utf-8") as fh:
        raw = json.load(fh)
    odds_path = os.path.join(DATA, "winamax_nhl_odds.json")
    if os.path.isfile(odds_path):
        try:
            with open(odds_path, encoding="utf-8") as fh:
                raw["winamaxOdds"] = json.load(fh)
            print("Winamax: cotes chargées avant calculs —",
                  len(raw["winamaxOdds"].get("outcomes") or []), "marchés", flush=True)
        except Exception as exc:
            raise RuntimeError("Cotes Winamax illisibles : moteur arrêté pour éviter une analyse sans cotes") from exc
    else:
        raise RuntimeError("data/winamax_nhl_odds.json absent : calculs annulés, cotes requises")
    out = run(raw)
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, "analyse.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"), ensure_ascii=False)
    print(f"data/analyse.json ({round(os.path.getsize(path)/1024/1024, 2)} Mo) — "
          f"{len(out['games'])} matchs, {sum(len(g['players']) for g in out['games'])} analyses joueur"
          f" en {round(time.time()-t0, 1)} s")
    return 0


RECENT_SEUIL = 20222023   # on ignore les saisons plus anciennes que 4 ans

LEAGUE_CONV = {
    "AHL": ("AHL", 0.40, 0.30, "American League"),
    "SHL": ("SHL", 0.42, 0.34, "1re div. suédoise"),
    "Liiga": ("Liiga", 0.42, 0.34, "1re div. finlandaise"),
    "KHL": ("KHL", 0.55, 0.46, "KHL"),
    "NL": ("NL", 0.55, 0.46, "1re div. suisse"),
    "CZE": ("CZE", 0.45, 0.35, "1re div. tchèque"),
    "NLB": ("NLB", 0.40, 0.30, "2e div. suisse"),
    "ALL": ("ALL", 0.40, 0.30, "1re div. allemande"),
    "ECHL": ("ECHL", 0.18, 0.13, "ECHL"),
    "OHL": ("OHL", 0.20, 0.15, "junior OHL"),
    "WHL": ("WHL", 0.20, 0.15, "junior WHL"),
    "QMJHL": ("QMJHL", 0.20, 0.15, "junior LHJMQ"),
    "USHL": ("USHL", 0.18, 0.13, "junior USHL"),
    "NCAA": ("NCAA", 0.35, 0.26, "université US"),
    "Slovakia": ("Slovakia", 0.35, 0.26, "1re div. slovaque"),
    "Slovakia2": ("Slovakia2", 0.22, 0.16, "2e div. slovaque"),
    "Austria": ("Austria", 0.35, 0.26, "1re div. autrichienne"),
    "Russia": ("Russia", 0.35, 0.26, "ligue russe"),
    "Russia2": ("Russia2", 0.22, 0.16, "2e div. russe"),
}


def rookie_record(p, ctx, land, bio, lg_sh_pct, preseason):
    """Joueur sans référence NHL (recrue / rappelé) : projection depuis sa
    dernière saison en ligue mineure, avec un facteur de conversion."""
    seuil = RECENT_SEUIL
    seasons = [x for x in (land or {}).get("seasons", [])
               if x.get("league") in LEAGUE_CONV and (x.get("season") or 0) >= seuil]
    seasons.sort(key=lambda x: (x.get("season") or 0), reverse=True)
    last = seasons[0] if seasons else None
    lg, conv_g, conv_a, lg_fr = LEAGUE_CONV.get((last or {}).get("league"),
                                                ("?", 0.25, 0.20, "ligue mineure"))
    pos = p.get("positionCode")
    name = f"{(p.get('firstName') or {}).get('default', '')} " \
           f"{(p.get('lastName') or {}).get('default', '')}".strip()

    # temps de glace attendu : rôle probable en NHL, pas la moyenne de ligue
    draft_year = bio.get("draftYear") or 2024
    if pos == "C" and draft_year <= 2024:
        toi = 16.0
    elif pos == "C":
        toi = 12.0
    elif pos == "LW":
        toi = 12.0
    elif pos == "RW":
        toi = 11.0
    else:
        toi = 15.0
    mult = 1.0 if (bio.get("gamesPlayed") or 0) == 0 else 0.9

    if last and (last.get("gp") or 0) >= 3:
        gp = last["gp"]
        ppg = last["pts"] / gp
        g_pg = last["g"] / gp
        a_pg = last["a"] / gp
        base = f"{last['pts']:.0f} points en {gp} matchs en {last['league']}"
    else:
        ppg = 0.55 if draft_year <= 2024 else 0.40
        g_pg = ppg * 0.42
        a_pg = ppg - g_pg
        base = (f"repêché au {bio.get('draftRound')}e tour en {draft_year}"
                if bio.get("draftYear") else "aucune statistique publique")

    conv = 0.55 * conv_g + 0.45 * conv_a
    ppg_nhl = ppg * conv * mult
    gpg_nhl = g_pg * conv_g * mult
    apg_nhl = a_pg * conv_a * mult
    shpg = 1.9 if draft_year <= 2024 else 1.4
    sh_pct = 0.085
    exp_sh = 0.5 * sh_pct + 0.5 * lg_sh_pct

    lam_g = gpg_nhl * shpg * ctx["defF"] * ctx["goalieF"] * ctx["shotsAggF"] ** 0.5
    lam_a = apg_nhl * 0.92 * ctx["goalieF"] * (0.55 + 0.45 * ctx["offF"]) + 2 * 0.30 * lam_g
    lam_p = lam_g + lam_a
    lam_g_nog = lam_g / ctx["goalieF"] if ctx["goalieF"] else lam_g
    lam_a_nog = (lam_a - 2 * 0.30 * lam_g) / ctx["goalieF"] + 2 * 0.30 * lam_g \
        if ctx["goalieF"] else lam_a

    # indice volontairement bas et plafonné au palier 2 : aucune référence NHL
    conf = 51.0 if not preseason else 49.0

    flags = ["recrue"]
    if ctx["b2b"]:
        flags.append("b2b")
    rec = {
        "id": p["id"], "name": name, "abbr": ctx["abbr"],
        "num": p.get("sweaterNumber"), "pos": pos,
        "shoots": p.get("shootsCatches"), "headshot": p.get("headshot"), "gp": 0,
        "raw": {"g": 0, "a": 0, "pts": 0, "sh": 0, "shPct": sh_pct, "expShPct": exp_sh,
                "toiMin": toi, "ppg": 0.0, "ppp": 0, "ppShare": 0.0, "evg": 0,
                "evp": 0, "fo": None, "pm": None},
        "perGame": {"g": round(gpg_nhl, 2), "a": round(apg_nhl, 2),
                    "pts": round(ppg_nhl, 2), "sh": round(shpg, 1)},
        "form": {"n": 0, "g": 0.0, "pts": 0.0, "sh": 0.0, "toiMin": None},
        "form3": {"n": 0, "g": 0, "pts": 0},
        "lambda": {"g": round(lam_g, 3), "a": round(lam_a, 3), "pts": round(lam_p, 3)},
        "lambdaSansGardien": {"g": round(lam_g_nog, 3), "a": round(lam_a_nog, 3)},
        "forme": {"n": 0, "g": 0, "a": 0, "pts": 0, "multG": 1.0, "multA": 1.0},
        "milestones": {"g": {"next": None, "gap": None, "f": 0.0},
                       "a": {"next": None, "gap": None, "f": 0.0},
                       "pts": {"next": None, "gap": None, "f": 0.0}},
        "flags": flags, "regressionRisk": 0.0, "opp": ctx["opp"],
        "h2h": {"n": 0, "pts": None, "g": None, "sh": None, "f": 1.0},
        "goalieF": ctx["goalieF"], "oppGoalie": (ctx["goalie"] or {}).get("name"),
        "recrue": {"ligue": lg, "ligueFr": lg_fr, "conv": conv,
                   "saison": (last or {}).get("season"), "equipe": (last or {}).get("team"),
                   "pts": (last or {}).get("pts"), "gp": (last or {}).get("gp"),
                   "rep": (f"{bio.get('draftRound')}e tour {draft_year}"
                           if bio.get("draftYear") else None),
                   "base": base, "confidence": conf},
    }
    for kind in ("buteur", "passeur", "pointeur"):  # marchés de la recrue
        lam = rec["lambda"][{"buteur": "g", "passeur": "a", "pointeur": "pts"}[kind]]
        prob = round(recal((1 - math.exp(-lam)) * calib(kind), kind), 4)
        rec[kind] = {"score": js_round(100 * prob, 1), "prob": prob,
                     "lam": round(lam, 3), "confidence": conf,
                     "palier": palier(conf), "etoiles": etoiles(palier(conf)),
                     "rank": None, "why": justify(kind, rec, ctx)}
    seuils_markets(rec, lam_g, lam_p, [], cap=2)
    for mk in SEUILS_MK:
        rec[mk]["confidence"] = conf
    bd = (bio or {}).get("birthDate") or (land or {}).get("birthDate") or ""
    rec["events"] = {"anniv": bool(bd) and len(bd) == 10
                     and bool(ctx.get("date")) and bd[5:] == ctx["date"][5:],
                     "carGP": 0, "nth": 1}
    return rec

def player_record(p, ctx, sk_by_season, log, active, ref, career, lg_sh_pct,
                  bios, rookies, preseason):
    stats = sk_by_season.get(active, {}).get(p["id"])
    if not stats or stats.get("gamesPlayed", 0) < MIN_GP:
        stats = sk_by_season.get(ref, {}).get(p["id"])

    bio = bios.get(str(p["id"])) or {}
    is_rookie = (bio.get("gamesPlayed") or 0) < 3

    if (not stats or stats.get("gamesPlayed", 0) < MIN_GP) and is_rookie:
        return rookie_record(p, ctx, rookies.get(str(p["id"])), bio, lg_sh_pct, preseason)
    if not stats or stats.get("gamesPlayed", 0) < MIN_GP:
        return None

    gp = stats.get("gamesPlayed", 0)
    g, a = stats.get("goals", 0) or 0, stats.get("assists", 0) or 0
    pts, sh = stats.get("points", 0) or 0, stats.get("shots", 0) or 0
    evg, ppg = stats.get("evGoals", 0) or 0, stats.get("ppGoals", 0) or 0
    ppp = stats.get("ppPoints", 0) or 0

    gpg, apg, ptg, shpg = g / gp, a / gp, pts / gp, sh / gp
    pp_share = (ppp / pts) if pts else 0.0
    ev_gpg = evg / gp
    sh_pct = (g / sh) if sh else None

    # --- petit échantillon (début de saison) : régression vers la saison d'avant.
    # 3 matchs ne font pas une moyenne : un défenseur à 3 buts en 3 matchs
    # affichait « 1,0 but/match ». On pondère gp/(gp+10) pour la saison en cours,
    # le complément vient de la saison de référence (≥ 20 matchs).
    if gp < 10:
        rs, rgp = {}, 0
        for _sx in sorted((x for x in sk_by_season if x < active), reverse=True):
            _cand = sk_by_season[_sx].get(p["id"]) or {}
            if (_cand.get("gamesPlayed") or 0) >= 20:
                rs, rgp = _cand, _cand["gamesPlayed"]
                break
        if rgp >= 20:
            w = gp / (gp + 10.0)
            gpg = w * gpg + (1 - w) * (rs.get("goals", 0) or 0) / rgp
            apg = w * apg + (1 - w) * (rs.get("assists", 0) or 0) / rgp
            ptg = w * ptg + (1 - w) * (rs.get("points", 0) or 0) / rgp
            shpg = w * shpg + (1 - w) * (rs.get("shots", 0) or 0) / rgp
            ev_gpg = w * ev_gpg + (1 - w) * (rs.get("evGoals", 0) or 0) / rgp
            r_pts = rs.get("points", 0) or 0
            if r_pts:
                pp_share = w * pp_share + (1 - w) * (rs.get("ppPoints", 0) or 0) / r_pts

    # --- 1. régression de l'efficacité de tir ---
    car = career.get(p["id"], {})
    reg = min(1.0, gp / 35)
    flags = []

    # --- 0. actu blessures (ESPN) : IR/Out = absent, Day-To-Day = doute ---
    _nom_news = _nrm(f"{(p.get('firstName') or {}).get('default', '')} "
                     f"{(p.get('lastName') or {}).get('default', '')}")
    newse = (ctx.get("news") or {}).get(_nom_news)
    if not newse:
        _fam = _nom_news.split()[-1] if _nom_news else ""
        if len(_fam) > 3:
            newse = (ctx.get("news") or {}).get(_fam)
    mult_news = float((newse or {}).get("mult") or 1.0)
    if newse:
        flags.append("news_blesse")
        if mult_news <= 0.2:
            flags.append("absent")
        else:
            flags.append("news_doute")
    risk, exp_sh = None, sh_pct
    if sh_pct and sh >= 40 and car.get("shPct") and car.get("sh", 0) >= 250:
        cible = 0.5 * car["shPct"] + 0.5 * lg_sh_pct
        e = (sh_pct - cible) / cible
        exp_sh = sh_pct * (1 - 0.45 * reg * e)
        risk = round((sh_pct - exp_sh) / sh_pct * 100, 1)
        if reg > 0.6 and e > 0.30:
            flags.append("tir_chaud")
        elif reg > 0.6 and e < -0.25:
            flags.append("tir_froid")
    if gp < 10:
        flags.append("echantillon")

    # --- 2. forme (5 derniers matchs) et absence ---
    form = log[:5]
    form3 = log[:3]
    f3g = sum(x.get("goals", 0) for x in form3)
    f3p = sum(x.get("points", 0) for x in form3)
    formG = formP = formSh = 0.0
    formToi = None
    if form:
        ft = sum(toi_sec(x.get("toi")) for x in form)          # secondes
        if ft:
            nb = len(form)
            formG = sum(x.get("goals", 0) for x in form) / nb
            formP = sum(x.get("points", 0) for x in form) / nb
            formSh = sum(x.get("shots", 0) for x in form) / nb
        formToi = ft / 60 / len(form)
        team_last = max((x.get("gameDate") or "") for x in log)
        if (form[0].get("gameDate") or "") < team_last:
            flags.append("absent")
    else:
        # log absent = joueur hors de l'échantillon récupéré, PAS un absent
        flags.append("hors_echantillon")
    if ctx["b2b"]:
        flags.append("b2b")
    if pp_share > 0.40 and ppp >= 8:
        flags.append("pp_gonfle")
    if form and ptg > 0 and formP >= ptg * 1.3 and formP >= 0.5:
        flags.append("en_hausse")

    # --- historique contre CET adversaire (10 derniers duos joueur/adversaire) ---
    h2h = [x for x in log[:10] if x.get("opponentAbbrev") == ctx["opp"]]
    h2h_f, h2h_pts_pg, h2h_g_pg, h2h_sh_pg = 1.0, None, None, None
    if len(h2h) >= 2 and ptg > 0:
        h2h_pts_pg = sum(x.get("points", 0) for x in h2h) / len(h2h)
        h2h_g_pg = sum(x.get("goals", 0) for x in h2h) / len(h2h)
        h2h_sh_pg = sum(x.get("shots", 0) for x in h2h) / len(h2h)
        h2h_f = clamp(h2h_pts_pg / ptg, 0.75, 1.35)

    # --- 3. objectifs / paliers ronds ---
    msG0, nxtG0, gapG0 = milestone(g, 10, 6)
    msA0, nxtA0, gapA0 = milestone(a, 25, 6)

    # --- 4. buts / passes / points attendus ---
    # 5v5 : pondéré par la défense adverse et le gardien adverse
    # --- la forme actuelle prime sur la moyenne carrière ---
    # mélange bayésien : les 5 derniers matchs comptent comme 5 matchs, la
    # saison comme 10 matchs « fantômes ». Un joueur à 3 pts/match depuis 4-5
    # matchs remonte fort, mais la série est bornée (×0,80 à ×1,80) pour
    # qu'un coup de chaud bref ne fabrique pas un faux favori.
    K_FORM = 10.0
    mult_g = mult_a = 1.0
    g5 = a5 = p5 = 0.0
    n_f = float(len(form)) if form else 0.0
    if form:
        g5 = float(sum(x.get("goals", 0) or 0 for x in form))
        a5 = float(sum(x.get("assists", 0) or 0 for x in form))
        p5 = float(sum(x.get("points", 0) or 0 for x in form))
        gpg_form = (g5 + K_FORM * gpg) / (n_f + K_FORM)
        apg_form = (a5 + K_FORM * apg) / (n_f + K_FORM)
        if gpg > 0:
            mult_g = clamp(gpg_form / gpg, 0.80, 1.80)
        if apg > 0:
            mult_a = clamp(apg_form / apg, 0.80, 1.80)

    ev_lam = ev_gpg * ctx["defF"] * ctx["goalieF"]
    # le taux global capte la qualité de l'équipe et le volume de tirs
    # (la forme passe désormais par les multiplicateurs, plus de double-compte)
    fg = gpg
    tot_lam = fg * ctx["defF"] * ctx["goalieF"] * ctx["shotsAggF"] ** 0.5
    lam_g = max(0.0, 0.60 * ev_lam + 0.40 * tot_lam) * h2h_f * mult_g
    # un % de tir au-dessus de sa moyenne 5 ans + ligue finit par redescendre :
    # on projette les buts sur le % de tir régressé, pas sur le % de tir constaté.
    if sh_pct and exp_sh:
        lam_g *= clamp(exp_sh / sh_pct, 0.70, 1.30)

    # passes : les siennes + une part de celles que ses propres buts génèrent (2 par but)
    lam_a = max(0.0, apg * mult_a * 0.92 * h2h_f * ctx["goalieF"] * (0.55 + 0.45 * ctx["offF"])
                + 2 * 0.30 * lam_g)
    # un joueur à 1 ou 2 unités d'un palier rond cherche ce point : léger bonus
    lam_g *= (1 + 0.08 * msG0)
    lam_a *= (1 + 0.08 * msA0)
    lam_g *= mult_news
    lam_a *= mult_news
    lam_p = lam_g + lam_a

    # λ sans l'effet gardien : permet de recalculer côté client si le gardien est corrigé
    lam_g_nog = lam_g / ctx["goalieF"] if ctx["goalieF"] else lam_g
    # la part "générée par ses propres buts" n'est pas multipliée par le facteur gardien
    lam_a_nog = (lam_a - 2 * 0.30 * lam_g) / ctx["goalieF"] + 2 * 0.30 * lam_g \
        if ctx["goalieF"] else lam_a

    prob_g = recal((1 - math.exp(-lam_g)) * calib("buteur"), "buteur")
    prob_a = recal((1 - math.exp(-lam_a)) * calib("passeur"), "passeur")
    prob_p = recal((1 - math.exp(-lam_p)) * calib("pointeur"), "pointeur")

    msG, nxtG, gapG = msG0, nxtG0, gapG0
    msA, nxtA, gapA = msA0, nxtA0, gapA0
    msP, nxtP, gapP = milestone(pts, 25, 6)
    msP50, nxtP50, gapP50 = milestone(pts, 50, 6)
    if msP50 > msP:
        msP, nxtP, gapP = msP50, nxtP50, gapP50

    name = f"{(p.get('firstName') or {}).get('default','')} " \
           f"{(p.get('lastName') or {}).get('default','')}".strip()
    rec = {
        "id": p["id"], "name": name, "abbr": ctx["abbr"],
        "num": p.get("sweaterNumber"), "pos": p.get("positionCode"),
        "shoots": p.get("shootsCatches"), "headshot": p.get("headshot"), "gp": gp,
        "raw": {"g": g, "a": a, "pts": pts, "sh": sh, "shPct": sh_pct, "expShPct": exp_sh,
                "toiMin": round(toi_sec(stats.get("timeOnIcePerGame")) / 60, 1),
                "ppg": ppg, "ppp": ppp, "ppShare": pp_share, "evg": evg,
                "evp": stats.get("evPoints", 0), "fo": stats.get("faceoffWinPct"),
                "pm": stats.get("plusMinus")},
        "perGame": {"g": round(gpg, 2), "a": round(apg, 2), "pts": round(ptg, 2),
                    "sh": round(shpg, 1)},
        "form": {"n": len(form), "g": round(formG, 2), "pts": round(formP, 2),
                 "sh": round(formSh, 1), "toiMin": round(formToi, 1) if formToi else None},
        "form3": {"n": len(form3), "g": f3g, "pts": f3p},
        "lambda": {"g": round(lam_g, 3), "a": round(lam_a, 3), "pts": round(lam_p, 3)},
        "lambdaSansGardien": {"g": round(lam_g_nog, 3), "a": round(lam_a_nog, 3)},
        "forme": {"n": int(n_f), "g": g5, "a": a5, "pts": p5,
                  "multG": round(mult_g, 3), "multA": round(mult_a, 3)},
        "news": ({"txt": ((newse.get("status") or "Blessé")
                          + (" — " + newse["comment"] if newse.get("comment") else ""))[:140],
                  "mult": mult_news} if newse else None),
        "milestones": {"g": {"next": nxtG, "gap": gapG, "f": round(msG, 2)},
                       "a": {"next": nxtA, "gap": gapA, "f": round(msA, 2)},
                       "pts": {"next": nxtP, "gap": gapP, "f": round(msP, 2)}},
        "flags": flags, "regressionRisk": risk, "opp": ctx["opp"],
        "h2h": {"n": len(h2h), "pts": h2h_pts_pg, "g": h2h_g_pg, "sh": h2h_sh_pg,
                "f": round(h2h_f, 2)},
        "goalieF": ctx["goalieF"], "oppGoalie": (ctx["goalie"] or {}).get("name"),
    }
    # événements : anniversaire le jour du match, Xᵉ match NHL
    bio_ev = bios.get(str(p["id"])) or {}
    bd = bio_ev.get("birthDate") or ""
    # la bio REST est parfois partielle : on garde le max des deux sources
    car_gp = max(bio_ev.get("gamesPlayed") or 0, car.get("gp") or 0)
    rec["events"] = {"anniv": bool(bd) and len(bd) == 10
                     and bool(ctx.get("date")) and bd[5:] == ctx["date"][5:],
                     "carGP": car_gp, "nth": (car_gp or 0) + 1}
    for kind in ("buteur", "passeur", "pointeur"):
        key, _ = UNITE[kind]
        # on stocke la probabilité arrondie à 4 décimales, et le score est calculé
        # à partir de CETTE valeur : c'est exactement ce que fait le recalcul côté
        # client, donc les égalités se départagent de la même façon des deux côtés.
        prob = round({"buteur": prob_g, "passeur": prob_a, "pointeur": prob_p}[kind], 4)
        lam = {"buteur": lam_g, "passeur": lam_a, "pointeur": lam_p}[kind]
        # score = probabilité : le rang, le score et l'indice restent strictement cohérents
        rec[kind] = {"score": js_round(100 * prob, 1),
                     "prob": prob, "lam": round(lam, 3),
                     "confidence": 0.0, "palier": 1, "etoiles": "☆☆☆☆☆", "rank": None,
                     "why": justify(kind, rec, ctx)}
    seuils_markets(rec, lam_g, lam_p, log)
    return rec


def justify(kind, rec, ctx):
    """Justification courte — uniquement des chiffres réels."""
    if "recrue" in rec["flags"]:
        rc = rec["recrue"]
        unite = UNITE[kind][1]
        val = rec["perGame"][{"buteur": "g", "passeur": "a", "pointeur": "pts"}[kind]]
        bits = [f"recrue sans référence NHL ({rc['base']})",
                f"projection {f2(val)} {unite}/match depuis {rc['ligueFr']}",
                f"TGL estimé {f1(rec['raw']['toiMin'])} min"]
        gg = ctx.get("goalie") or {}
        if gg.get("sv"):
            bits.append(f"{gg['name']} en face : {pc(gg['sv'])}, {f2(gg.get('gaa'))} MOY")
        bits.append(f"défense adverse × {f2(ctx['defF'])}")
        txt = " · ".join(bits) + "."
        if rc.get("rep"):
            txt += f" {rc['rep'].capitalize()}."
        txt += " ⚠ projection indicative, indice plafonné à 2 étoiles."
        if "b2b" in rec["flags"]:
            txt += " ⚠ back-to-back."
        return txt

    r, gg = rec["raw"], ctx["goalie"]
    key, unite = UNITE[kind]
    bits = []
    if r["toiMin"]:
        bits.append(f"TGL {f1(r['toiMin'])} min/match")
    bits.append(f"{f1(rec['perGame']['sh'])} tir/match")
    fm = rec.get("forme") or {}
    if fm.get("n", 0) >= 3 and max(fm.get("multG", 1.0), fm.get("multA", 1.0)) >= 1.2:
        bits.append(f"🔥 en forme : {f2(fm['pts'] / fm['n'])} pts/match sur ses "
                    f"{fm['n']} derniers (saison : {f2(rec['perGame'].get('pts') or 0)})")
    nw = rec.get("news")
    if nw:
        bits.append("📰 " + nw["txt"])
    if kind == "buteur":
        bits.append(f"{f2(rec['perGame']['g'])} but/match à {pc(r['shPct'])} de réussite")
        if rec["regressionRisk"] is not None and abs(rec["regressionRisk"]) >= 6:
            sens = ("intenable, régression attendue" if rec["regressionRisk"] > 0
                    else "réussite froide, marge de hausse")
            bits.append(f"% de tir {sens} ({pc(r['expShPct'])} projeté)")
    elif kind == "passeur":
        bits.append(f"{f2(rec['perGame']['a'])} passe/match")
    else:
        bits.append(f"{f2(rec['perGame']['pts'])} point/match")
        if r["ppShare"] > 0.25:
            bits.append(f"dont {pc(r['ppShare'], 0)} en avantage numérique")
    if gg and gg.get("sv"):
        bits.append(f"{gg['name']} en face {pc(gg['sv'])} / {f2(gg.get('gaa'))}")
    if ctx.get("oppGa"):
        bits.append(f"{ctx['oppNameFr']} concède {f2(ctx['oppGa'])} but/match")
    else:
        bits.append(f"défense adverse × {f2(ctx['defF'])}")
    txt = " · ".join(bits) + "."

    ms = rec["milestones"][key]
    if ms["next"] and ms["gap"] and 0 < ms["gap"] <= 6:
        deja = rec["raw"][{"g": "g", "a": "a", "pts": "pts"}[key]]
        txt += f" Objectif : {deja} {unite} cette saison, à {ms['gap']} des {ms['next']}."
    if rec["form"]["n"]:
        if kind == "buteur":
            txt += (f" Forme ({rec['form']['n']} dern.) : {dfr(rec['form']['g'])} but, "
                    f"{dfr(rec['form']['pts'])} pt.")
        else:
            txt += f" Forme ({rec['form']['n']} dern.) : {dfr(rec['form']['pts'])} pt/match."
    h = rec.get("h2h") or {}
    if h.get("n", 0) >= 2 and h.get("pts") is not None:
        txt += (f" Contre {ctx['opp']} : {h['n']} duels, {dfr(h['pts'])} pt/match"
                f" ({dfr(h['f'], 2)}× sa moyenne).")
    if "en_hausse" in rec["flags"]:
        txt += " ↗ en hausse nette sur 5 matchs."
    if "absent" in rec["flags"]:
        txt += " ⚠ n'a pas joué le dernier match de son équipe."
    elif "hors_echantillon" in rec["flags"]:
        txt += " ℹ forme récente non mesurée (hors échantillon suivi)."
    if "b2b" in rec["flags"]:
        txt += " ⚠ back-to-back."
    if "pp_gonfle" in rec["flags"] and kind == "buteur":
        txt += f" ⚠ {pc(r['ppShare'], 0)} de ses points viennent de l'AN."
    return coupe(txt)


def coupe(txt, max_len=430):
    """Filet : on ne livre jamais une justification à rallonge."""
    if len(txt) <= max_len:
        return txt
    t = txt[:max_len]
    i = t.rfind(". ")
    return (t[:i + 1] if i > max_len // 2 else t[:max_len - 1].rstrip(" ,") + "…")


if __name__ == "__main__":
    main()
