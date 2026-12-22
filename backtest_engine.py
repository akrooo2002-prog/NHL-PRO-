#!/usr/bin/env python3
"""Replay chronologique du cœur joueur NHL PRO (sans calibration future).
IMPORTANT: univers des candidats = joueurs du boxscore final (biais de lineup).
Le script rejoue player_record() avec les game logs strictement antérieurs.
Gardien/équipes/absences sont neutralisés faute d'instantanés historiques fiables.
"""
import argparse, concurrent.futures, json, math, os, sys, time, urllib.request
from collections import defaultdict
import engine

BASE="https://api-web.nhle.com/v1"
TEAMS="ANA BOS BUF CGY CAR CHI COL CBJ DAL DET EDM FLA LAK MIN MTL NSH NJD NYI NYR OTT PHI PIT SJS SEA STL TBL TOR UTA VAN VGK WSH WPG".split()
HEAD={"User-Agent":"NHL-PRO-engine-replay/1.0","Accept":"application/json"}
CACHE={}
def get(path):
    if path in CACHE:return CACHE[path]
    try:
        req=urllib.request.Request(BASE+path,headers=HEAD)
        with urllib.request.urlopen(req,timeout=25) as f:d=json.loads(f.read())
    except Exception as e:
        print("API warning",path,str(e)[:120],file=sys.stderr);d={}
    CACHE[path]=d
    return d
def season_games(team,season):
    d=get(f"/club-schedule-season/{team}/{season}") or {}
    return [g for g in d.get("games",[]) if g.get("gameType")==2 and g.get("gameState") in ("OFF","FINAL","CRIT")]
def box(gid):return get(f"/gamecenter/{gid}/boxscore") or {}
def plog(pid,season):return (get(f"/player/{pid}/game-log/{season}/2") or {}).get("gameLog",[]) or []
def landing(pid):return get(f"/player/{pid}/landing") or {}
def num(x,k):return float(x.get(k,0) or 0)
def name_parts(p):
    nm=((p.get("name") or {}).get("default") or p.get("name") or "").strip().split()
    return ({"default":" ".join(nm[:-1]) or "Unknown"},{"default":nm[-1] if nm else "Unknown"})
def metric(rows,probkey,hitkey):
    vals=[(x[probkey],x[hitkey]) for g in rows for x in g["players"]]
    if not vals:return {}
    n=len(vals); eps=1e-8
    b=sum((p-y)**2 for p,y in vals)/n
    ll=-sum(y*math.log(max(eps,p))+(1-y)*math.log(max(eps,1-p)) for p,y in vals)/n
    picks=[x for g in rows for x in sorted(g["players"],key=lambda z:z[probkey],reverse=True)[:3]]
    return {"observations":n,"brier":round(b,5),"logloss":round(ll,5),
            "top3_hit_rate":round(sum(x[hitkey] for x in picks)/max(1,len(picks)),5),
            "top3_picks":len(picks)}
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--season",default="20262027");ap.add_argument("--games",type=int,default=100)
    ap.add_argument("--workers",type=int,default=12);ap.add_argument("--out",default="data/backtest_engine.json")
    a=ap.parse_args(); year=int(a.season[:4]); prev=f"{year-1}{year}"
    # Interdire explicitement l'auto-calibration sur l'ensemble des résultats futurs.
    engine._CALIB={};engine._PLATT={}
    print("1/5 Calendrier historique…",flush=True)
    allg={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
        for gs in ex.map(lambda t:season_games(t,a.season),TEAMS):
            for g in gs:allg[str(g["id"])]=g
    games=sorted(allg.values(),key=lambda g:(g.get("gameDate") or "",g.get("startTimeUTC") or ""))[-a.games:]
    if not games:raise SystemExit("Aucun match terminé.")
    print(f"2/5 Boxscores {len(games)} matchs…",flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:boxes=list(ex.map(lambda g:box(g["id"]),games))
    roster=defaultdict(dict); outcomes={}; player_games=defaultdict(set)
    for g,b in zip(games,boxes):
        gid=str(g["id"]);outcomes[gid]={};pgs=b.get("playerByGameStats") or {}
        for side,abbr in (("awayTeam",g.get("awayTeam",{}).get("abbrev")),("homeTeam",g.get("homeTeam",{}).get("abbrev"))):
            team=pgs.get(side) or {}
            for group in ("forwards","defensemen"):
                for p in team.get(group,[]):
                    pid=str(p.get("playerId") or "")
                    if not pid:continue
                    p=dict(p);p["id"]=int(pid)
                    p["firstName"],p["lastName"]=name_parts(p)
                    p["positionCode"]=p.get("position") or ("D" if group=="defensemen" else "F")
                    p["sweaterNumber"]=p.get("sweaterNumber");p["headshot"]=p.get("headshot")
                    roster[gid][pid]=(abbr,p)
                    player_games[pid].add(gid)
                    outcomes[gid][pid]={"g":int(num(p,"goals")),"a":int(num(p,"assists")),"pts":int(num(p,"points"))}
    pids=sorted(player_games)
    print(f"3/5 Historique NHL pour {len(pids)} joueurs…",flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
        logs=dict(zip(pids,ex.map(lambda pid:plog(pid,a.season),pids)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
        lands=dict(zip(pids,ex.map(landing,pids)))
    rows=[];skipped=0
    for ix,(g,b) in enumerate(zip(games,boxes),1):
        day=g.get("gameDate") or "";gid=str(g["id"])
        players=[]
        for pid,(abbr,p) in roster[gid].items():
            log=sorted([x for x in logs.get(pid,[]) if (x.get("gameDate") or "")<day],
                       key=lambda x:x.get("gameDate") or "",reverse=True)
            if len(log)<3:continue
            gp=len(log); goals=sum(num(x,"goals") for x in log);assists=sum(num(x,"assists") for x in log)
            points=sum(num(x,"points") for x in log);shots=sum(num(x,"shots") for x in log)
            toi=sum(engine.toi_sec(x.get("toi")) for x in log)/gp
            stats={"playerId":int(pid),"gamesPlayed":gp,"goals":goals,"assists":assists,
                   "points":points,"shots":shots,"evGoals":goals,"ppGoals":0,"ppPoints":0,
                   "timeOnIcePerGame":toi}
            season_rows={int(pid):stats}
            land=lands.get(pid) or {}
            bio={"gamesPlayed":(land.get("careerTotals") or {}).get("regularSeason",{}).get("gamesPlayed",0),
                 "birthDate":land.get("birthDate")}
            career={"g":goals,"sh":shots,"gp":gp,"shPct":goals/shots if shots else None}
            ctx={"abbr":abbr,"opp":(g.get("homeTeam",{}).get("abbrev") if abbr==g.get("awayTeam",{}).get("abbrev") else g.get("awayTeam",{}).get("abbrev")),
                 "date":day,"nameFr":abbr,"oppNameFr":"","oppGa":None,"oppSa":None,
                 "defF":1.0,"shotsAggF":1.0,"offF":1.0,"pkF":1.0,"pkPct":80.0,"ppPct":20.0,
                 "goalieF":1.0,"goalie":None,"b2b":False,"news":{}}
            # Neutraliser calibration et facteurs non reconstructibles plutôt que d'injecter du futur.
            try:
                rec=engine.player_record(p,ctx,{a.season:season_rows,prev:{}},log,a.season,prev,
                                         {int(pid):career},0.10,{pid:bio},{},False)
            except Exception as e:
                skipped+=1
                if skipped<=5:print(f"player_record ignoré {pid}: {e}",flush=True)
                continue
            actual=outcomes[gid].get(pid,{})
            players.append({"playerId":pid,"name":rec["name"],"team":abbr,
                "p_goal":rec["buteur"]["prob"],"p_assist":rec["passeur"]["prob"],"p_point":rec["pointeur"]["prob"],
                "goal":int(actual.get("g",0)>0),"assist":int(actual.get("a",0)>0),
                "point":int(actual.get("pts",0)>0),"gp_prior":gp})
        if players:
            rows.append({"gameId":gid,"date":day,"away":g.get("awayTeam",{}).get("abbrev"),
                         "home":g.get("homeTeam",{}).get("abbrev"),"players":players})
        if ix%20==0:print(f"   {ix}/{len(games)} matchs traités — {len(rows)} exploitables",flush=True)
    result={"method":"nhl_pro_player_record_historical_replay","season":a.season,
      "games_requested":a.games,"games_evaluated":len(rows),"skipped_player_records":skipped,
      "candidate_scope":"joueurs du boxscore final : biais rétrospectif de composition",
      "pregame_data":"game logs filtrés strictement avant gameDate; minimum 3 matchs",
      "engine":"engine.player_record() réel; calibration future désactivée",
      "neutralized_inputs":["gardien adverse","défense/tirs équipe","blessures","back-to-back","power play",
                            "historique de carrière multi-saisons incomplet"],
      "markets":{"goal":metric(rows,"p_goal","goal"),"assist":metric(rows,"p_assist","assist"),
                 "point":metric(rows,"p_point","point")},
      "games":rows,"generatedUtc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())}
    os.makedirs(os.path.dirname(a.out) or ".",exist_ok=True)
    with open(a.out,"w",encoding="utf-8") as f:json.dump(result,f,ensure_ascii=False)
    print("5/5 Résultats:",json.dumps({k:v for k,v in result.items() if k!="games"},ensure_ascii=False,indent=2),flush=True)
if __name__=="__main__":main()
