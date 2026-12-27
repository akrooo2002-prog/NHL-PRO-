"""
Pipeline de données pour l'app de pronostics NHL.

Aspire l'API officielle NHL et prépare tout ce dont le moteur a besoin :
  - les matchs à venir (présaison + saison régulière)
  - les effectifs actuels des 32 équipes
  - les stats de la saison de référence ET de la saison en cours
  - le game-log (match par match) des meilleurs pointeurs -> forme, TGL, absences
  - les gardiens : partant probable (booléen "starter" du boxscore) + stats saison

Usage:  python3 fetch_pronos.py [jours_a_venir=21]
"""
import json
import os
import re
import sys
import time
import threading
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "data")
WEB = "https://api-web.nhle.com/v1"
REST = "https://api.nhle.com/stats/rest/en"
UA = {"User-Agent": "Mozilla/5.0 (compatible; NHL-Pronos/1.0)", "Accept": "application/json"}
SEASONS = ["20212022", "20222023", "20232024", "20242025", "20252026", "20262027"]
LOG_PER_TEAM = 25       # game-logs récupérés par équipe (forme + détection d'absence)
BOX_PER_TEAM = 4        # boxscores pour repérer le gardien partant
WORKERS = 10


def get(url, params=None, tries=4):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception as exc:
            last = exc
            code = getattr(exc, "code", None)
            if code == 404:
                return None
            # Conserver le corps renvoyé par l'API NHL : il explique souvent
            # précisément le paramètre invalide derrière un HTTP 400.
            if code:
                try:
                    body = exc.read().decode("utf-8", "replace").strip()
                    if body:
                        print(f"  !! réponse HTTP {code} : {body[:1200]}")
                except Exception:
                    pass
            time.sleep(0.6 * (i + 1))
    print(f"  !! échec {url} : {last}")
    return None


def season_id(date_iso):
    y = int(date_iso[:4])
    return f"{y}{y+1}" if int(date_iso[5:7]) >= 8 else f"{y-1}{y}"


def fetch_games(days):
    """Calendrier sur N jours à partir d'aujourd'hui."""
    today = time.strftime("%Y-%m-%d", time.gmtime())
    games, seen = [], set()
    for i in range(days):
        d = time.strftime("%Y-%m-%d", time.gmtime(time.time() + i * 86400))
        sched = get(f"{WEB}/schedule/{d}")
        if not sched:
            continue
        for week in sched.get("gameWeek", []):
            if week.get("date") != d:
                continue
            for g in week.get("games", []):
                if g["id"] in seen:
                    continue
                seen.add(g["id"])
                games.append({
                    "id": g["id"], "date": week["date"], "season": g["season"],
                    "gameType": g["gameType"], "startUtc": g["startTimeUTC"],
                    "state": g.get("gameState"),
                    "away": g["awayTeam"]["abbrev"], "home": g["homeTeam"]["abbrev"],
                    "awayName": (g["awayTeam"].get("name") or {}).get("default"),
                    "homeName": (g["homeTeam"].get("name") or {}).get("default"),
                    "venue": g.get("venue", {}).get("default"),
                    "linkFr": g.get("gameCenterLink"),
                })
    games.sort(key=lambda g: (g["date"], g["startUtc"]))
    return games


def matchs_veille():
    """Matchs d'hier : sans eux, un back-to-back du jour passe inaperçu."""
    hier = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
    sched = get(f"{WEB}/schedule/{hier}") or {}
    return [{"date": hier, "away": g["awayTeam"]["abbrev"], "home": g["homeTeam"]["abbrev"]}
            for w in sched.get("gameWeek", []) if w.get("date") == hier
            for g in w.get("games", [])]


def forme_equipes():
    """Buts marqués / encaissés sur les 10 derniers matchs de chaque équipe."""
    d = get(f"{WEB}/standings/now") or {}
    return {(t.get("teamAbbrev") or {}).get("default"): {
                "l10GP": t.get("l10GamesPlayed"), "l10GF": t.get("l10GoalsFor"),
                "l10GA": t.get("l10GoalsAgainst")}
            for t in d.get("standings") or []}


def resultats_saisons():
    """Scores des matchs terminés (saison en cours et précédente) pour le modèle
    de match calibré au labo. Liste vide si la collecte est incomplète."""
    cur = int(season_id(time.strftime("%Y-%m-%d", time.gmtime())))
    equipes = ("ANA ARI BOS BUF CGY CAR CHI COL CBJ DAL DET EDM FLA LAK MIN MTL NSH NJD "
               "NYI NYR OTT PHI PIT SJS SEA STL TBL TOR UTA VAN VGK WSH WPG").split()
    jeux = {}

    def calendrier(args):
        equipe, saison = args
        return saison, (get(f"{WEB}/club-schedule-season/{equipe}/{saison}") or {}).get("games", [])

    with ThreadPoolExecutor(6) as ex:
        demandes = [(t, s) for s in (cur - 20002, cur - 10001, cur) for t in equipes]
        for saison, liste in ex.map(calendrier, demandes):
            for g in liste:
                if g.get("gameType") != 2 or g.get("gameState") not in ("OFF", "FINAL"):
                    continue
                jeux[g["id"]] = {
                    "id": g["id"], "date": g["gameDate"], "season": saison,
                    "home": g["homeTeam"]["abbrev"], "away": g["awayTeam"]["abbrev"],
                    "hs": g["homeTeam"]["score"], "as": g["awayTeam"]["score"]}
    precedente = sum(1 for g in jeux.values() if g["season"] == cur - 10001)
    if precedente < 1250:
        print(f"     ! saison précédente incomplète ({precedente} matchs) : ancien calcul")
        return []
    return list(jeux.values())


def fetch_game_par_id(date_iso, gid):
    """La fiche calendrier d'UN match à une date donnée (analyse instantanée)."""
    sched = get(f"{WEB}/schedule/{date_iso}")
    if not sched:
        return None
    for week in sched.get("gameWeek", []):
        for g in week.get("games", []):
            if g["id"] == gid:
                return {
                    "id": g["id"], "date": week["date"], "season": g["season"],
                    "gameType": g["gameType"], "startUtc": g["startTimeUTC"],
                    "state": g.get("gameState"),
                    "away": g["awayTeam"]["abbrev"], "home": g["homeTeam"]["abbrev"],
                    "awayName": (g["awayTeam"].get("name") or {}).get("default"),
                    "homeName": (g["homeTeam"].get("name") or {}).get("default"),
                    "venue": g.get("venue", {}).get("default"),
                    "linkFr": g.get("gameCenterLink"),
                }
    return None


def fetch_team_index():
    """id / abréviation / nom EN + FR / logo des 32 équipes."""
    today = time.strftime("%Y-%m-%d", time.gmtime())
    d = get(f"{WEB}/schedule-calendar/{today}") or {}
    out = {}
    for t in d.get("teams", []):
        out[t["abbrev"]] = {
            "id": t.get("id"), "abbr": t["abbrev"],
            "nameEn": (t.get("name") or {}).get("default"),
            "nameFr": (t.get("name") or {}).get("fr"),
            "logo": t.get("logo"), "darkLogo": t.get("darkLogo"),
        }
    return out


_CLUB_STATS_CACHE = {}
_CLUB_STATS_LOCK = threading.Lock()


def _num(row, *keys):
    for key in keys:
        value = row.get(key)
        if isinstance(value, (int, float)):
            return value
    return 0


def _club_stats_for_season(season):
    """Construit les tableaux compatibles moteur depuis l'API NHL Web club-stats.
    Les joueurs sont regroupés par playerId (transferts inclus).
    Les stats collectives sont dérivées des totaux joueurs/gardiens ; PK/PP,
    non exposés par cette route, restent neutres plutôt que d'être inventés."""
    season = str(season)
    if season in _CLUB_STATS_CACHE:
        return _CLUB_STATS_CACHE[season]

    with _CLUB_STATS_LOCK:
        if season in _CLUB_STATS_CACHE:
            return _CLUB_STATS_CACHE[season]

        index = fetch_team_index()
        # Arizona est le même club que Utah avant le changement de nom
        # (saison 2024-25). L'API conserve l'ancien tricod ARI pour ces saisons.
        api_teams = [(abbr, "ARI" if abbr == "UTA" and int(season) < 20242025 else abbr)
                     for abbr in sorted(index)]
        skaters_by_id, goalies_by_id, team_rows = {}, {}, []

        def load_team(pair):
            abbr, api_abbr = pair
            return abbr, get(f"{WEB}/club-stats/{api_abbr}/{season}/2", tries=3)

        with ThreadPoolExecutor(min(WORKERS, 8)) as ex:
            results = list(ex.map(load_team, api_teams))

        for abbr, data in results:
            if not data:
                continue
            sk_rows = data.get("skaters") or []
            go_rows = data.get("goalies") or []
            if not isinstance(sk_rows, list) or not isinstance(go_rows, list):
                continue

            team_gp = max([_num(x, "gamesPlayed") for x in sk_rows] or [0])
            team_goals = sum(_num(x, "goals") for x in sk_rows)
            team_ga = sum(_num(x, "goalsAgainst") for x in go_rows)
            team_sa = sum(_num(x, "shotsAgainst") for x in go_rows)
            team_rows.append({
                "franchiseName": (index.get(abbr) or {}).get("nameEn") or abbr,
                "gamesPlayed": team_gp,
                "goalsForPerGame": team_goals / team_gp if team_gp else 0,
                "shotsForPerGame": (sum(_num(x, "shots") for x in sk_rows) / team_gp
                                    if team_gp else 0),
                "goalsAgainstPerGame": team_ga / team_gp if team_gp else 0,
                "shotsAgainstPerGame": team_sa / team_gp if team_gp else 0,
                # club-stats ne publie pas les taux spéciaux d'équipe.
                # Valeurs neutres : aucune équipe n'est artificiellement favorisée.
                "penaltyKillPct": 80.0,
                "powerPlayPct": 20.0,
            })

            for src in sk_rows:
                pid = src.get("playerId")
                if pid is None:
                    continue
                dst = skaters_by_id.setdefault(pid, {
                    "playerId": pid, "skaterFullName": "",
                    "goals": 0, "assists": 0, "points": 0, "shots": 0,
                    "gamesPlayed": 0, "evGoals": 0, "ppGoals": 0,
                    "ppPoints": 0, "teamAbbrevs": set(),
                })
                first = (src.get("firstName") or {}).get("default", "")
                last = (src.get("lastName") or {}).get("default", "")
                dst["skaterFullName"] = (first + " " + last).strip()
                for key in ("goals", "assists", "points", "shots", "gamesPlayed"):
                    dst[key] += _num(src, key)
                toi = _num(src, "avgTimeOnIcePerGame", "timeOnIcePerGame")
                if toi:
                    n = _num(src, "gamesPlayed")
                    dst["toiTotal"] = dst.get("toiTotal", 0) + toi * n
                    dst["toiMatchs"] = dst.get("toiMatchs", 0) + n
                    dst["timeOnIcePerGame"] = dst["toiTotal"] / max(1, dst["toiMatchs"])
                pp_goals = _num(src, "powerPlayGoals", "ppGoals")
                sh_goals = _num(src, "shorthandedGoals", "shGoals")
                dst["ppGoals"] += pp_goals
                dst["ppPoints"] += _num(src, "powerPlayPoints", "ppPoints")
                dst["evGoals"] += max(0, _num(src, "goals") - pp_goals - sh_goals)
                dst["teamAbbrevs"].add(abbr)

            for src in go_rows:
                pid = src.get("playerId")
                if pid is None:
                    continue
                dst = goalies_by_id.setdefault(pid, {
                    "playerId": pid, "goalieFullName": "",
                    "gamesPlayed": 0, "gamesStarted": 0, "wins": 0,
                    "losses": 0, "otLosses": 0, "goalsAgainst": 0,
                    "shotsAgainst": 0, "saves": 0, "shutouts": 0,
                    "timeOnIce": 0, "gaaWeighted": 0.0, "gaaWeight": 0,
                    "teamAbbrevs": set(),
                })
                first = (src.get("firstName") or {}).get("default", "")
                last = (src.get("lastName") or {}).get("default", "")
                dst["goalieFullName"] = (first + " " + last).strip()
                for key in ("gamesPlayed", "gamesStarted", "wins", "losses",
                            "otLosses", "goalsAgainst", "shotsAgainst", "saves",
                            "shutouts", "timeOnIce"):
                    dst[key] += _num(src, key)
                src_gaa = _num(src, "goalsAgainstAverage")
                src_gp = _num(src, "gamesPlayed")
                if src_gaa and src_gp:
                    dst["gaaWeighted"] += src_gaa * src_gp
                    dst["gaaWeight"] += src_gp
                dst["teamAbbrevs"].add(abbr)

        skaters = list(skaters_by_id.values())
        goalies = list(goalies_by_id.values())
        for row in skaters:
            row["teamAbbrevs"] = ",".join(sorted(row["teamAbbrevs"]))
            row["shootingPct"] = (100 * row["goals"] / row["shots"]) if row["shots"] else 0
        for row in goalies:
            row["teamAbbrevs"] = ",".join(sorted(row["teamAbbrevs"]))
            row["savePct"] = (row["saves"] / row["shotsAgainst"]
                              if row["shotsAgainst"] else 0)
            row["goalsAgainstAverage"] = (
                row["gaaWeighted"] / row["gaaWeight"] if row["gaaWeight"] else 0)
            row.pop("gaaWeighted", None)
            row.pop("gaaWeight", None)

        result = (skaters, goalies, team_rows)
        _CLUB_STATS_CACHE[season] = result
        print(f"     NHL Web club-stats {season}: {len(skaters)} patineurs, "
              f"{len(goalies)} gardiens, {len(team_rows)} équipes")
        return result


def fetch_skaters(season):
    return _club_stats_for_season(season)[0]


def fetch_goalies(season):
    return _club_stats_for_season(season)[1]


def fetch_teams(season):
    return _club_stats_for_season(season)[2]

def fetch_bios(pids):
    """Les bios Stats REST sont indisponibles avec les filtres testés.
    Les profils officiels NHL Web sont désormais la source unique."""
    return {}


def fetch_landing(pid):
    """Profil officiel NHL : carrière, repêchage, latéralité et saisons."""
    d = get(f"{WEB}/player/{pid}/landing", tries=3)
    if not d:
        return None
    career = (d.get("careerTotals") or {}).get("regularSeason") or {}
    draft = d.get("draftDetails") or {}
    seasons = []
    for x in (d.get("seasonTotals") or []):
        if x.get("gameTypeId") != 2 or (x.get("gamesPlayed") or 0) < 3:
            continue
        seasons.append({
            "season": x.get("season"), "league": x.get("leagueAbbrev"),
            "team": x.get("teamAbbrevs"), "gp": x.get("gamesPlayed"),
            "g": x.get("goals"), "a": x.get("assists"), "pts": x.get("points")
        })
    return {
        "birthDate": d.get("birthDate"),
        "gamesPlayed": career.get("gamesPlayed") or 0,
        "draftYear": draft.get("year"),
        "draftRound": draft.get("round"),
        "draftOverall": draft.get("overallPick"),
        "shootsCatches": d.get("shootsCatches"),
        "seasons": seasons,
    }


def collecte(games, log=print, saisons=None, workers=None, box=None, logs_n=None):
    """Toute la collecte NHL pour une liste de matchs. Avec une seule paire
    d'équipes (mode instantané), rend un payload complet mais ciblé.
    Format de sortie : pronos.json."""
    t0 = time.time()
    seasons = saisons or SEASONS
    nw = workers or WORKERS
    nbox = box or BOX_PER_TEAM
    nlogs = logs_n or LOG_PER_TEAM
    teams = sorted({g["away"] for g in games} | {g["home"] for g in games})
    log(f"     {len(teams)} équipes concernées")

    log("1b/6 index des équipes…")
    team_index = fetch_team_index()
    log(f"     {len(team_index)} équipes")

    log("2/6 effectifs…")
    rosters = {}
    with ThreadPoolExecutor(nw) as ex:
        futs = {ex.submit(get, f"{WEB}/roster/{t}/current"): t for t in teams}
        for f in as_completed(futs):
            rosters[futs[f]] = f.result() or {}
    log(f"     {sum(len(r.get('forwards', [])) + len(r.get('defensemen', [])) for r in rosters.values())} joueurs")

    log("3/6 stats par saison…")
    skaters, goalies, teams_stats = {}, {}, {}
    with ThreadPoolExecutor(nw) as ex:
        futs = {}
        for s in seasons:
            futs[ex.submit(fetch_skaters, s)] = ("sk", s)
            futs[ex.submit(fetch_goalies, s)] = ("go", s)
            futs[ex.submit(fetch_teams, s)] = ("ts", s)
        for f in as_completed(futs):
            kind, s = futs[f]
            d = f.result()
            if d:
                {"sk": skaters, "go": goalies, "ts": teams_stats}[kind][s] = d
    # une saison n'est exploitable que si les 3 volets sont là
    for s in list(skaters):
        if s not in goalies or s not in teams_stats:
            skaters.pop(s, None)
    for s in seasons:
        if s in skaters:
            gp = sum(r.get("gamesPlayed", 0) for r in teams_stats[s]) // 2
            log(f"     {s}: {len(skaters[s])} patineurs, {len(goalies[s])} gardiens, {gp} matchs joués")

    log("4/6 game-logs (forme, TGL, absences)…")
    # Saison de référence = la plus récente avec un échantillon SOLIDE
    # (>= 160 matchs cumulés par équipe, soit ~5 par équipe). En tout début de
    # saison, la nouvelle saison n'a quasi aucune statistique : basculer dessus
    # viderait les classements — on garde alors la saison précédente.
    joues = {s: sum(r.get("gamesPlayed", 0) for r in teams_stats.get(s, [])) for s in skaters}
    solides = [s for s in joues if joues[s] >= 160]
    exploitables = [s for s in joues if joues[s] > 0]
    if not exploitables:
        raise RuntimeError(
            "Aucune statistique NHL exploitable n'a été récupérée "
            "(skaters, gardiens et équipes). Vérifier l'API NHL et les paramètres "
            "de saison ; collecte interrompue sans écraser les données existantes."
        )
    ref = max(solides) if solides else max(exploitables)
    targets = []
    for t in teams:
        r = rosters.get(t, {})
        sk = sorted(r.get("forwards", []) + r.get("defensemen", []), key=lambda p: p.get("id", 0))
        base = {x["playerId"]: x for x in skaters.get(ref, [])}
        sk.sort(key=lambda p: (base.get(p["id"], {}).get("points", 0)), reverse=True)
        targets.extend((t, p["id"]) for p in sk[:nlogs])
    glogs = {}
    with ThreadPoolExecutor(nw) as ex:
        futs = {ex.submit(get, f"{WEB}/player/{pid}/game-log/{ref}/2"): pid for _, pid in targets}
        for i, f in enumerate(as_completed(futs), 1):
            d = f.result()
            # les 12 derniers matchs suffisent (forme, TGL, absences)
            glogs[str(futs[f])] = (d or {}).get("gameLog", [])[:nlogs]
            if i % 100 == 0:
                log(f"     {i}/{len(futs)}")
    log(f"     {sum(1 for v in glogs.values() if v)} game-logs non vides")

    log("5/6 gardiens partants (boxscores)…")
    starts, starters = {}, {}
    with ThreadPoolExecutor(nw) as ex:
        futs = {}
        for t in teams:
            sch = ex.submit(get, f"{WEB}/club-schedule-season/{t}/{ref}")
            futs[sch] = t
        for f in as_completed(futs):
            t = futs[f]
            d = f.result() or {}
            gs = [g for g in d.get("games", []) if g.get("gameType") == 2]
            starts[t] = [g["id"] for g in gs[-nbox:]]

    boxes = {}
    with ThreadPoolExecutor(nw) as ex:
        futs = {ex.submit(get, f"{WEB}/gamecenter/{gid}/boxscore"): (t, gid)
                for t, ids in starts.items() for gid in ids}
        for f in as_completed(futs):
            t, gid = futs[f]
            d = f.result()
            if not d:
                continue
            pbg = d.get("playerByGameStats", {})
            for side, code in (("awayTeam", d.get("awayTeam", {}).get("abbrev")),
                               ("homeTeam", d.get("homeTeam", {}).get("abbrev"))):
                for g in pbg.get(side, {}).get("goalies", []):
                    if g.get("starter"):
                        starters.setdefault(code, []).append({
                            "playerId": g["playerId"],
                            "name": (g.get("name") or {}).get("default"),
                            "gameId": gid, "date": d.get("gameDate"),
                            "saves": g.get("saves"), "shotsAgainst": g.get("shotsAgainst"),
                            "savePctg": g.get("savePctg"), "decision": g.get("decision"),
                        })
    for t in starters:
        starters[t].sort(key=lambda x: x["date"] or "", reverse=True)
    log(f"     partant identifié pour {len(starters)} équipes")

    log("5b/6 recrues : carrière NHL, repêchage, dernières saisons en ligues mineures…")
    known = set()
    for srows in skaters.values():
        known.update(r["playerId"] for r in srows)
    roster_ids = []
    for t in teams:
        r = rosters.get(t, {})
        for grp in ("forwards", "defensemen"):
            roster_ids.extend(p["id"] for p in r.get(grp, []))
    roster_ids = sorted(set(roster_ids))
    # Un seul profil par joueur : il fournit à la fois l'expérience NHL,
    # le repêchage et les saisons dans les ligues de développement.
    profiles = {}
    with ThreadPoolExecutor(nw) as ex:
        futs = {ex.submit(fetch_landing, p): p for p in roster_ids}
        for i, f in enumerate(as_completed(futs), 1):
            pid = str(futs[f])
            try:
                d = f.result()
            except Exception as exc:
                log(f"     profil NHL {pid} indisponible : {exc}")
                d = None
            if d:
                profiles[pid] = d
            if i % 100 == 0:
                log(f"     profils NHL : {i}/{len(futs)}")
    bios = {pid: {k: v for k, v in profile.items()
                  if k in ("birthDate", "gamesPlayed", "draftYear", "draftRound",
                           "draftOverall", "shootsCatches")}
            for pid, profile in profiles.items()}
    # Le moteur ne projette en recrue que les joueurs sans minimum NHL.
    rookies = {pid: profile for pid, profile in profiles.items()
               if (profile.get("gamesPlayed") or 0) < 3}
    n_vets = sum(1 for profile in profiles.values()
                 if (profile.get("gamesPlayed") or 0) >= 3)
    log(f"     {len(profiles)}/{len(roster_ids)} profils NHL récupérés ; "
        f"{n_vets} avec expérience NHL, {len(rookies)} sans 3 matchs NHL")

    log("6/6 écriture…")
    payload = {
        "generatedUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "refSeason": ref, "currentSeason": season_id(time.strftime("%Y-%m-%d", time.gmtime())),
        "games": games, "teams": teams, "teamIndex": team_index,
        "rosters": rosters, "skaters": skaters, "goalies": goalies,
        "teamStats": teams_stats, "gameLogs": glogs, "recentStarters": starters,
        "bios": bios, "rookies": rookies,
        "overrides": {},
    }
    return payload


# ---------- gardiens CONFIRMÉS par les clubs (Daily Faceoff) ----------
# Les équipes annoncent officiellement leur partant dans la journée ; Daily
# Faceoff les centralise avec le statut « Confirmed ». On n'injecte QUE les
# confirmés — le reste demeure une estimation. Le pipeline repasse toutes les
# 2 heures : chaque confirmation est captée au fil de l'eau.
DFO_URL = "https://www.dailyfaceoff.com/starting-goalies"
DFO_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
          "Accept": "text/html"}


def _norme(s):
    return (unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore")
            .decode().lower().strip())


ESPN_INJ = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/injuries"


def worker_verifs():
    """Télécharge les picks déjà vérifiés par le bot (KV du worker) : le moteur
    s'en sert pour auto-calibrer ses probabilités marché par marché."""
    try:
        r = get("https://nhl-telegram-bot.akro-nhl-pronos.workers.dev/verifs", tries=2)
        picks = (r or {}).get("picks") or []
        if picks:
            with open(os.path.join(OUT, "verifs.json"), "w", encoding="utf-8") as fh:
                json.dump(picks, fh, ensure_ascii=False)
            print(f"     calibrage : {len(picks)} picks vérifiés téléchargés du bot")
    except Exception as e:
        print(f"     calibrage indisponible ({e}) — dernier verifs.json conservé")


def espn_blesses(payload):
    """Blessés/incertains (ESPN, sans clé) → {ABBR: [{name,status,comment,mult}]}.
    IR/Out = absent (λ ×0,10) · Day-To-Day/Questionable = doute (λ ×0,65)."""
    try:
        d = get(ESPN_INJ) or {}
    except Exception as e:
        print(f"     ESPN blessés indisponible : {e}")
        return {}
    nom2abbr = {}
    for ab, t in (payload.get("teamIndex") or {}).items():
        if t.get("nameEn"):
            nom2abbr[_norme(t["nameEn"])] = ab
    out, n = {}, 0
    for t in d.get("injuries") or []:
        ab = nom2abbr.get(_norme(t.get("displayName")))
        if not ab:
            continue
        for i in t.get("injuries") or []:
            ath = i.get("athlete") or {}
            nom = ath.get("displayName")
            if not nom:
                continue
            statut = (i.get("status") or "").lower()
            com = str(i.get("longComment") or i.get("shortComment") or "")
            if len(com) <= 5:            # commentaire du type « ir » : sans intérêt
                com = ""
            if statut in ("injured reserve", "out") or "long term" in statut:
                mult = 0.10
            elif "day-to-day" in statut or "questionable" in statut:
                mult = 0.65
            else:
                mult = 0.80
            out.setdefault(ab, []).append({"name": nom, "status": i.get("status"),
                                           "comment": com[:110], "mult": mult})
            n += 1
    print(f"     ESPN : {n} blessés sur {len(out)} équipes")
    return out


def dailyfaceoff_overrides(payload):
    """Gardiens partants (Daily Faceoff) → overrides {id_match: {"goalies": {...}}}."""
    try:
        req = urllib.request.Request(DFO_URL, headers=DFO_UA)
        html = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "replace")
        m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>',
                      html, re.S)
        rows = ((json.loads(m.group(1)).get("props", {}).get("pageProps", {}) or {})
                .get("data") or [])
    except Exception as e:
        print(f"     Daily Faceoff indisponible (estimations conservées) : {e}")
        return {}, {}
    nom2abbr = {}
    for ab, t in (payload.get("teamIndex") or {}).items():
        if t.get("nameEn"):
            nom2abbr[_norme(t["nameEn"])] = ab
    par_date = {}
    for g in payload["games"]:
        par_date.setdefault(g["date"], {})[g["away"]] = g
        par_date.setdefault(g["date"], {})[g["home"]] = g

    def pid_gardien(abbr, nom):
        cible = _norme(nom)
        if not cible:
            return None
        for gg in (payload.get("rosters", {}).get(abbr, {}) or {}).get("goalies", []):
            plein = _norme(f"{(gg.get('firstName') or {}).get('default', '')} "
                           f"{(gg.get('lastName') or {}).get('default', '')}")
            if plein == cible:
                return gg["id"]
        for gg in (payload.get("rosters", {}).get(abbr, {}) or {}).get("goalies", []):
            plein = _norme(f"{(gg.get('firstName') or {}).get('default', '')} "
                           f"{(gg.get('lastName') or {}).get('default', '')}")
            if cible.split()[-1] and cible.split()[-1] in plein.split():
                return gg["id"]
        return None

    out, probables, n_ok, n_rate = {}, {}, 0, 0
    for r in rows:
        jour = par_date.get(r.get("date"))
        if not jour:
            continue
        for cote, cle_eq, cle_gk, cle_st in (
                ("away", "awayTeamName", "awayGoalieName", "awayNewsStrengthName"),
                ("home", "homeTeamName", "homeGoalieName", "homeNewsStrengthName")):
            if not r.get(cle_gk):
                continue
            ab = nom2abbr.get(_norme(r.get(cle_eq)))
            g = jour.get(ab) if ab else None
            if not g:
                continue
            pid = pid_gardien(ab, r.get(cle_gk))
            if pid is None:
                n_rate += 1
                continue
            # seul le statut « Confirmed » vaut confirmation ; « Likely »,
            # « Unconfirmed » ou vide restent une annonce à vérifier
            if _norme(r.get(cle_st)) == "confirmed":
                ent = out.setdefault(str(g["id"]), {"goalies": {}, "absents": []})
                ent["goalies"][cote] = pid
                n_ok += 1
            else:
                probables.setdefault(str(g["id"]), {})[cote] = pid
    msg = f"     Daily Faceoff : {n_ok} gardien(s) confirmé(s), {sum(map(len, probables.values()))} probable(s)"
    if n_rate:
        msg += f", {n_rate} non retrouvé(s) dans les effectifs"
    print(msg)
    return out, probables


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    days = int(argv[0]) if argv and argv[0].isdigit() else 35
    os.makedirs(OUT, exist_ok=True)
    t0 = time.time()
    print("1/6 calendrier…")
    games = fetch_games(days)
    print(f"     {len(games)} matchs sur {days} jours")
    payload = collecte(games)
    print("     matchs de la veille et forme des équipes…")
    payload["recentGames"] = matchs_veille()
    payload["standings"] = forme_equipes()
    print("     résultats des deux saisons (modèle de match)…")
    payload["resultats"] = resultats_saisons()
    print("     gardiens confirmés (Daily Faceoff)…")
    payload["overrides"], payload["probables"] = dailyfaceoff_overrides(payload)
    print("     blessés (ESPN)…")
    payload["newsBlesses"] = espn_blesses(payload)
    worker_verifs()
    path = os.path.join(OUT, "pronos.json")
    with open(path, "w") as fh:
        json.dump(payload, fh, separators=(",", ":"))
    print(f"     data/pronos.json ({round(os.path.getsize(path)/1024/1024, 2)} Mo) "
          f"en {round(time.time()-t0, 1)} s")
    return 0


def collecte_un_match(game):
    """Analyse instantanée : la collecte complète, mais pour UN match.
    Saisons récentes seulement + plus de workers : ~5-6 s au lieu de ~40."""
    return collecte([game], log=lambda *a, **k: None,
                    saisons=[x for x in SEASONS if int(x) >= 20232024],
                    workers=16)


if __name__ == "__main__":
    sys.exit(main())
