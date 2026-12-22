#!/usr/bin/env python3
"""Replay historique exploratoire NHL — baseline joueur sans fuite de stats du match.
Usage: python3 backtest_replay.py --season 20262027 --games 100
Les joueurs évalués sont ceux du boxscore du match (univers connu après match):
ce test mesure le classement des joueurs participants, PAS la prédiction de lineup.
"""
import argparse, concurrent.futures, json, math, os, time, urllib.request
from collections import defaultdict

BASE = "https://api-web.nhle.com/v1"
TEAMS = "ANA BOS BUF CGY CAR CHI COL CBJ DAL DET EDM FLA LAK MIN MTL NSH NJD NYI NYR OTT PHI PIT SJS SEA STL TBL TOR UTA VAN VGK WSH WPG".split()
HEADERS = {"User-Agent": "NHL-PRO-historical-replay/1.0", "Accept": "application/json"}
CACHE = {}

def get(path):
    if path in CACHE: return CACHE[path]
    req = urllib.request.Request(BASE + path, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=25) as r: data=json.loads(r.read())
    except Exception: data={}
    CACHE[path]=data
    return data

def season_games(team, season):
    d=get(f"/club-schedule-season/{team}/{season}") or {}
    return [g for g in d.get("games",[]) if g.get("gameType")==2 and g.get("gameState") in ("OFF","FINAL","CRIT")]

def box(gid):
    return get(f"/gamecenter/{gid}/boxscore") or {}

def player_log(pid, season):
    d=get(f"/player/{pid}/game-log/{season}/2") or {}
    return d.get("gameLog",[]) or []

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--season",default="20262027")
    ap.add_argument("--games",type=int,default=100)
    ap.add_argument("--workers",type=int,default=12)
    ap.add_argument("--out",default="data/backtest_replay.json")
    args=ap.parse_args()
    print(f"1/4 Calendrier {args.season}…",flush=True)
    games={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        for rows in ex.map(lambda t:season_games(t,args.season),TEAMS):
            for g in rows: games[str(g.get("id"))]=g
    ordered=sorted(games.values(),key=lambda g:(g.get("gameDate") or "",g.get("startTimeUTC") or ""))
    if not ordered: raise SystemExit("Aucun match terminé trouvé pour cette saison.")
    target=ordered[-args.games:]
    print(f"2/4 Boxscores : {len(target)} matchs…",flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        boxes=list(ex.map(lambda g:box(g["id"]),target))
    participants=defaultdict(set)
    outcomes={}
    for g,b in zip(target,boxes):
        gid=str(g["id"]); outcomes[gid]={}
        stats=b.get("playerByGameStats") or {}
        for side in ("awayTeam","homeTeam"):
            for p in (stats.get(side) or {}).get("forwards",[])+(stats.get(side) or {}).get("defensemen",[]):
                pid=str(p.get("playerId") or "")
                if not pid: continue
                participants[pid].add(gid)
                outcomes[gid][pid]={"g":int(p.get(" goals",p.get("goals",0)) or 0),
                                    "a":int(p.get("assists",0) or 0)}
    pids=list(participants)
    print(f"3/4 Game-logs pour {len(pids)} joueurs…",flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        logs=dict(zip(pids,ex.map(lambda p:player_log(p,args.season),pids)))
    # Pour chaque match, moyenne par match strictement antérieure; aucun événement du match courant.
    rows=[]
    for g in target:
        gid=str(g["id"]); day=g.get("gameDate","")
        candidates=[]
        for pid in participants:
            log=logs.get(pid,[])
            prior=[x for x in log if (x.get("gameDate") or "") < day]
            if len(prior)<3 or gid not in participants[pid]: continue
            n=len(prior)
            avg_g=sum(float(x.get("goals",0) or 0) for x in prior)/n
            avg_a=sum(float(x.get("assists",0) or 0) for x in prior)/n
            # Poisson sur moyennes pré-match, sans calibration ni facteurs équipe.
            pg=1-math.exp(-avg_g)
            pp=1-math.exp(-(avg_g+avg_a))
            actual=outcomes.get(gid,{}).get(pid,{})
            candidates.append({"playerId":pid,"gp_prior":n,"p_goal":pg,"p_point":pp,
                               "goal":int(actual.get("g",0)>0),
                               "point":int(actual.get("g",0)+actual.get("a",0)>0)})
        if candidates:
            rows.append({"gameId":gid,"date":day,"away":g.get("awayTeam",{}).get("abbrev"),
                         "home":g.get("homeTeam",{}).get("abbrev"),"players":candidates})
    def metrics(mk, outcome):
        vals=[(p[mk],p[outcome]) for r in rows for p in r["players"]]
        if not vals:return {}
        n=len(vals); b=sum((p-y)**2 for p,y in vals)/n
        ll=-sum(y*math.log(max(1e-8,p))+(1-y)*math.log(max(1e-8,1-p)) for p,y in vals)/n
        ranked=[]
        for r in rows:
            ranked.extend(sorted(r["players"],key=lambda x:x[mk],reverse=True)[:3])
        hits=sum(x[outcome] for x in ranked)
        return {"n_player_games":n,"brier":round(b,5),"logloss":round(ll,5),
                "top3_hit_rate":round(hits/max(1,len(ranked)),5),"top3_picks":len(ranked)}
    result={"method":"exploratory_player_baseline","season":args.season,"games_requested":args.games,
            "games_evaluated":len(rows),"candidate_scope":"participants from final boxscore; retrospective lineup leakage",
            "pregame_stats":"player game-log rows strictly before gameDate; minimum 3 prior games",
            "markets":{"goal":{"probability":"1-exp(-prior goals/game)","metrics":metrics("p_goal","goal")},
                       "point":{"probability":"1-exp(-prior points/game)","metrics":metrics("p_point","point")}},
            "games":rows,"generatedUtc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())}
    os.makedirs(os.path.dirname(args.out) or ".",exist_ok=True)
    with open(args.out,"w",encoding="utf-8") as f: json.dump(result,f,ensure_ascii=False)
    print("4/4 Résultat :",json.dumps({k:v for k,v in result.items() if k not in ("games",)},ensure_ascii=False,indent=2))
    print("Fichier :",args.out)

if __name__=="__main__": main()
