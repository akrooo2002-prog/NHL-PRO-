#!/usr/bin/env python3
"""NHL PRO official data collector (stdlib only).
Stats REST/Cayenne is the canonical season source; api-web supplies schedule,
standings, rosters, game logs and play-by-play. Writes atomically after validation.
"""
from __future__ import annotations
import argparse, json, os, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

STATS="https://api.nhle.com/stats/rest/en"
WEB="https://api-web.nhle.com/v1"
UA="Mozilla/5.0 (compatible; NHLPRO/1.0; +https://github.com/akrooo2002-prog/NHL-PRO-)"

REPORT_CATALOG={
"skater":["bios","faceoffpercentages","faceoffwins","goalsForAgainst","penalties","penaltyShots","penaltykill","percentages","powerplay","puckPossessions","realtime","scoringRates","scoringpergame","shootout","shottype","summary","summaryshooting","timeonice"],
"goalie":["advanced","bios","daysrest","penaltyShots","savesByStrength","shootout","startedVsRelieved","summary"],
"team":["daysbetweengames","faceoffpercentages","faceoffwins","goalgames","goalsagainstbystrength","goalsagainstbystrengthgoaliepull","goalsbyperiod","goalsforbystrength","goalsforbystrengthgoaliepull","leadingtrailing","outshootoutshotby","penalties","penaltykill","penaltykilltime","percentages","powerplay","powerplaytime","realtime","savePercentage","scoretrailfirst","shootout","shottype","summary","summaryshooting"]}
TEAM_SORT=[[{"property":"points","direction":"DESC"},{"property":"wins","direction":"DESC"},{"property":"teamId","direction":"ASC"}],[{"property":"teamId","direction":"ASC"}]]

def current_season_id(now=None):
    d=now or datetime.now(timezone.utc); y=d.year if d.month>=8 else d.year-1
    return int(f"{y}{y+1}")

class NHLClient:
    def __init__(self, delay_s=.15, timeout_s=30): self.delay_s=delay_s; self.timeout_s=timeout_s
    def get(self,url):
        last=None
        for attempt,wait in enumerate((0,5,15)):
            if wait: time.sleep(wait)
            req=urllib.request.Request(url,headers={"User-Agent":UA,"Accept":"application/json"})
            try:
                with urllib.request.urlopen(req,timeout=self.timeout_s) as r: return json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                body=e.read().decode(errors="replace")[:400]
                if e.code==400 or e.code not in (429,500,502,503,504) or attempt==2:
                    raise RuntimeError(f"HTTP {e.code}: {url} :: {body}") from e
                last=e
            except Exception as e:
                if attempt==2: raise
                last=e
        raise RuntimeError(f"NHL request failed: {last}")
    def stats_page(self,endpoint,season,game_type=2,sort=None,start=0,limit=100):
        sort=sort or [{"property":"playerId","direction":"ASC"}]
        q=urllib.parse.urlencode({"isAggregate":"false","isGame":"false","sort":json.dumps(sort,separators=(",",":")),"start":start,"limit":limit,"cayenneExp":f"gameTypeId={game_type} and seasonId<={season} and seasonId>={season}"})
        return self.get(f"{STATS}/{endpoint}?{q}")
    def stats_all(self,endpoint,season,game_type=2,sorts=None,limit=100):
        candidates=sorts or [[{"property":"playerId","direction":"ASC"}]]
        chosen=None; rows=[]; total=None; start=0
        while True:
            if chosen is None:
                error=None
                for candidate in candidates:
                    try: page=self.stats_page(endpoint,season,game_type,candidate,start,limit); chosen=candidate; break
                    except RuntimeError as e:
                        error=e
                        if "HTTP 400" not in str(e): raise
                else: raise error
            else: page=self.stats_page(endpoint,season,game_type,chosen,start,limit)
            batch=page.get("data") or []; total=page.get("total",total); rows.extend(batch)
            if not batch or len(rows)>= (total or 0) or len(batch)<limit: break
            start+=limit; time.sleep(self.delay_s)
        return rows,total,chosen
    def web(self,path): return self.get(f"{WEB}/{path.lstrip('/')}")
    def core(self,season,game_type=2,date_str=None,rosters=False):
        sk,st,_=self.stats_all("skater/summary",season,game_type)
        rt,rt_total,_=self.stats_all("skater/realtime",season,game_type)
        rtmap={r.get("playerId"):r for r in rt}
        sk_ids={r.get("playerId") for r in sk}
        rt_ids=set(rtmap)
        if sk_ids != rt_ids:
            raise RuntimeError(f"PlayerId mismatch between NHL summary/realtime: summary={len(sk_ids)} realtime={len(rt_ids)} missing_realtime={len(sk_ids-rt_ids)} extra_realtime={len(rt_ids-sk_ids)}")
        for r in sk:
            x=rtmap.get(r.get("playerId"),{})
            for k in ("hits","hitsPer60","blockedShots","blockedShotsPer60","giveaways","giveawaysPer60","takeaways","takeawaysPer60"):
                if k in x: r[k]=x[k]
        goalies,gt,_=self.stats_all("goalie/summary",season,game_type)
        teams,tt,_=self.stats_all("team/summary",season,game_type,TEAM_SORT,50)
        standings=self.web("standings/now").get("standings") or []
        date_str=date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        games=[]
        for day in self.web(f"scoreboard/{date_str}").get("gamesByDate") or []:
            if day.get("date")!=date_str: continue
            for g in day.get("games") or []:
                games.append({"id":g.get("id"),"date":date_str,"away":(g.get("awayTeam") or {}).get("abbrev"),"home":(g.get("homeTeam") or {}).get("abbrev"),"away_score":(g.get("awayTeam") or {}).get("score"),"home_score":(g.get("homeTeam") or {}).get("score"),"game_state":g.get("gameState"),"start_time_utc":g.get("startTimeUTC")})
        payload={"updated_at":datetime.now(timezone.utc).isoformat(),"source":"NHL official Stats REST (Cayenne) + api-web.nhle.com/v1","season_id":season,"game_type":game_type,"counts":{"skaters":len(sk),"skaters_summary_total":st,"skaters_realtime_total":rt_total,"goalies":len(goalies),"goalies_total":gt,"teams":len(teams),"teams_total":tt,"standings":len(standings),"schedule_games":len(games)},"skaters":sk,"goalies":goalies,"teams":teams,"standings":standings,"schedule":{"focused_date":date_str,"games":games}}
        payload["app_map"]={}
        for r in sk:
            pid=r.get("playerId"); gp=r.get("gamesPlayed") or 0
            if pid is None: continue
            def pg(k): return round(r[k]/gp,4) if gp and isinstance(r.get(k),(int,float)) else None
            payload["app_map"][str(pid)]={"name":r.get("skaterFullName"),"team":r.get("teamAbbrevs"),"position":r.get("positionCode"),"games_played":gp,"perGame":{"g":pg("goals"),"a":pg("assists"),"pts":pg("points"),"sh":pg("shots"),"hits":pg("hits"),"blocks":pg("blockedShots")},"totals":{k:r.get(k) for k in ("goals","assists","points","shots","hits","blockedShots","plusMinus","penaltyMinutes")},"time_on_ice_per_game_sec":r.get("timeOnIcePerGame")}
        if rosters:
            payload["rosters"]={}
            for row in standings:
                ab=row.get("teamAbbrev"); ab=ab.get("default") if isinstance(ab,dict) else ab
                if ab:
                    try: payload["rosters"][ab]=self.web(f"roster/{ab}/current")
                    except Exception as e: payload["rosters"][ab]={"error":str(e)}
                    time.sleep(self.delay_s)
        return payload
    def reports(self,season,game_type=2):
        out={}; index={}
        for group,names in REPORT_CATALOG.items():
            out[group]={}
            for name in names:
                endpoint=f"{group}/{name}"; start=time.monotonic()
                try:
                    rows,total,sort=self.stats_all(endpoint,season,game_type,TEAM_SORT if group=="team" else None,50 if group=="team" else 100)
                    out[group][name]={"total":total,"sort_used":sort,"data":rows}
                    index[endpoint]={"status":"ok","rows":len(rows),"total":total,"duration_s":round(time.monotonic()-start,2)}
                except Exception as e:
                    out[group][name]={"error":f"{type(e).__name__}: {e}"}
                    index[endpoint]={"status":"error","error":str(e)[:300]}
                time.sleep(self.delay_s)
        return out,index
    def game_log(self,pid,season,game_type=2):
        return self.web(f"player/{int(pid)}/game-log/{season}/{game_type}").get("gameLog") or []

def aggregate_boxscore(pbp):
    """Pure play-by-play aggregation; shootout attempts are isolated from official SOG."""
    away=pbp.get("awayTeam") or {}; home=pbp.get("homeTeam") or {}
    names={}
    for rs in pbp.get("rosterSpots") or []:
        first=(rs.get("firstName") or {}).get("default","")
        last=(rs.get("lastName") or {}).get("default","")
        names[rs.get("playerId")]=(first+" "+last).strip() or None
    players={}
    def P(pid):
        if pid is None: return None
        return players.setdefault(pid,{"player_id":pid,"name":names.get(pid),"goals":0,"assists":0,"points":0,"shots":0,"missedShots":0,"blockedShots":0,"attempts":0,"hits":0,"giveaways":0,"takeaways":0,"faceoffWins":0,"faceoffLosses":0,"pim":0,"penaltiesDrawn":0,"shotsAgainst":0,"saves":0,"goalsAgainst":0,"shootoutGoals":0,"shootoutAttempts":0,"shootoutSaves":0})
    goals={away.get("id"):0,home.get("id"):0}; sog={away.get("id"):0,home.get("id"):0}; so=[]
    for play in pbp.get("plays") or []:
        d=play.get("details") or {}; typ=play.get("typeDescKey"); owner=d.get("eventOwnerTeamId")
        if (play.get("periodDescriptor") or {}).get("periodType")=="SO":
            if typ=="goal":
                x=P(d.get("scoringPlayerId"))
                if x: x["shootoutGoals"]+=1; x["shootoutAttempts"]+=1
                if owner is not None: so.append(owner)
            elif typ=="shot-on-goal":
                x=P(d.get("shootingPlayerId"))
                if x: x["shootoutAttempts"]+=1
                x=P(d.get("goalieInNetId"))
                if x: x["shootoutSaves"]+=1
            continue
        if typ=="goal":
            x=P(d.get("scoringPlayerId"))
            if x: x["goals"]+=1; x["points"]+=1; x["shots"]+=1; x["attempts"]+=1
            for key in ("assist1PlayerId","assist2PlayerId"):
                x=P(d.get(key))
                if x: x["assists"]+=1; x["points"]+=1
            x=P(d.get("goalieInNetId"))
            if x: x["shotsAgainst"]+=1; x["goalsAgainst"]+=1
            if owner in goals: goals[owner]+=1; sog[owner]+=1
        elif typ=="shot-on-goal":
            x=P(d.get("shootingPlayerId"))
            if x: x["shots"]+=1; x["attempts"]+=1
            x=P(d.get("goalieInNetId"))
            if x: x["shotsAgainst"]+=1; x["saves"]+=1
            if owner in sog: sog[owner]+=1
        elif typ=="missed-shot":
            x=P(d.get("shootingPlayerId"))
            if x: x["missedShots"]+=1; x["attempts"]+=1
        elif typ=="blocked-shot":
            x=P(d.get("blockingPlayerId"))
            if x: x["blockedShots"]+=1
            x=P(d.get("shootingPlayerId"))
            if x: x["attempts"]+=1
        elif typ=="hit":
            x=P(d.get("hittingPlayerId"))
            if x: x["hits"]+=1
        elif typ in ("giveaway","takeaway"):
            x=P(d.get("playerId"))
            if x: x[typ+"s"]+=1
        elif typ=="faceoff":
            x=P(d.get("winningPlayerId"))
            if x: x["faceoffWins"]+=1
            x=P(d.get("losingPlayerId"))
            if x: x["faceoffLosses"]+=1
        elif typ=="penalty":
            x=P(d.get("committedByPlayerId"))
            if x: x["pim"]+=int(d.get("duration") or 0)
            x=P(d.get("drawnByPlayerId"))
            if x: x["penaltiesDrawn"]+=1
    if so and so[-1] in goals: goals[so[-1]]+=1
    def side(team):
        tid=team.get("id")
        return {"abbrev":team.get("abbrev"),"id":tid,"score_official":team.get("score"),"sog_official":team.get("sog"),"goals_agreges":goals.get(tid,0),"sog_agreges":sog.get(tid,0)}
    return {"game_id":pbp.get("id"),"away":side(away),"home":side(home),"plays_total":len(pbp.get("plays") or []),"players":sorted(players.values(),key=lambda x:(-x["points"],-x["shots"],str(x.get("name")))),"validation":{"goals_match":goals.get(away.get("id"))==away.get("score") and goals.get(home.get("id"))==home.get("score"),"sog_match":sog.get(away.get("id"))==away.get("sog") and sog.get(home.get("id"))==home.get("sog")}}

def collect_boxscores(client,date_str,games):
    out=[]
    for g in games:
        rec={"game_id":g["id"],"date":g["date"],"away":g["away"],"home":g["home"],"game_state":g["game_state"]}
        if str(g["game_state"]).upper() in ("FINAL","OFF"):
            try:
                pbp=client.web(f"gamecenter/{g['id']}/play-by-play")
                agg=aggregate_boxscore(pbp)
                rec.update(status="ok",boxscore=agg)
                if not all(agg["validation"].values()):
                    rec["status"]="validation_error"
            except Exception as e: rec.update(status="error",error=str(e))
        else: rec["status"]="not_started_or_live"
        out.append(rec); time.sleep(client.delay_s)
    return out

def collect(season=None,game_type=2,date_str=None,rosters=False,all_reports=False,reports_dir="data/nhl_reports",game_logs_top=0,boxscores=False):
    c=NHLClient(); season=int(season or current_season_id())
    p=c.core(season,game_type,date_str,rosters)
    if p["counts"]["skaters"]!=p["counts"]["skaters_summary_total"] or p["counts"]["skaters"]!=p["counts"]["skaters_realtime_total"]:
        raise RuntimeError(f"Patinerurs incomplets ou non alignes: {p['counts']}")
    if not p["counts"]["goalies"] or not p["counts"]["teams"] or len(p["standings"])<30:
        raise RuntimeError(f"Collecte NHL incomplete: {p['counts']}")
    if all_reports:
        reports,index=c.reports(season,game_type); p["reports_index"]=index
        p["counts"]["reports_ok"]=sum(x.get("status")=="ok" for x in index.values()); p["counts"]["reports_total"]=len(index)
        for group,items in reports.items():
            os.makedirs(os.path.join(reports_dir,group),exist_ok=True)
            for name,obj in items.items():
                with open(os.path.join(reports_dir,group,name+".json"),"w",encoding="utf-8") as f: json.dump({"endpoint":group+"/"+name,"season_id":season,"game_type":game_type,"updated_at":p["updated_at"],**obj},f,ensure_ascii=False)
        os.makedirs(reports_dir,exist_ok=True)
        with open(os.path.join(reports_dir,"index.json"),"w",encoding="utf-8") as f: json.dump({"updated_at":p["updated_at"],"reports":index},f,ensure_ascii=False,indent=2)
    if game_logs_top:
        top=sorted(p["skaters"],key=lambda x:-(x.get("points") or 0))[:int(game_logs_top)]
        p["game_logs"]={}
        for r in top:
            pid=r.get("playerId")
            try: p["game_logs"][str(pid)]=c.game_log(pid,season,game_type)
            except Exception as e: p["game_logs"][str(pid)]={"error":str(e)}
            time.sleep(c.delay_s)
    if boxscores:
        p["boxscores"] = collect_boxscores(c, p["schedule"]["focused_date"], p["schedule"]["games"])
    return p

def atomic_write(path,payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)),exist_ok=True)
    tmp=path+".tmp"
    with open(tmp,"w",encoding="utf-8") as f: json.dump(payload,f,ensure_ascii=False,separators=(",",":"))
    os.replace(tmp,path)

def main():
    a=argparse.ArgumentParser()
    a.add_argument("--season",type=int); a.add_argument("--game-type",type=int,default=2); a.add_argument("--date")
    a.add_argument("--rosters",action="store_true"); a.add_argument("--all-reports",action="store_true")
    a.add_argument("--reports-dir",default="data/nhl_reports"); a.add_argument("--game-logs-top",type=int,default=0)
    a.add_argument("--boxscores",action="store_true")
    a.add_argument("--output",default="data/nhl_stats.json")
    x=a.parse_args(); p=collect(x.season,x.game_type,x.date,x.rosters,x.all_reports,x.reports_dir,x.game_logs_top,x.boxscores)
    atomic_write(x.output,p); print("OK",json.dumps(p["counts"],ensure_ascii=False)); return 0
if __name__=="__main__": raise SystemExit(main())
