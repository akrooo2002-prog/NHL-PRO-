#!/usr/bin/env python3
"""Collecte officielle NHL Stats REST + API-Web. Python stdlib uniquement."""
from __future__ import annotations
import argparse, json, os, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

STATS_BASE="https://api.nhle.com/stats/rest/en"
WEB_BASE="https://api-web.nhle.com/v1"
UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
REPORT_CATALOG={
 "skater":["bios","faceoffpercentages","faceoffwins","goalsForAgainst","penalties","penaltyShots","penaltykill","percentages","powerplay","puckPossessions","realtime","scoringRates","scoringpergame","shootout","shottype","summary","summaryshooting","timeonice"],
 "goalie":["advanced","bios","daysrest","penaltyShots","savesByStrength","shootout","startedVsRelieved","summary"],
 "team":["daysbetweengames","faceoffpercentages","faceoffwins","goalgames","goalsagainstbystrength","goalsagainstbystrengthgoaliepull","goalsbyperiod","goalsforbystrength","goalsforbystrengthgoaliepull","leadingtrailing","outshootoutshotby","penalties","penaltykill","penaltykilltime","percentages","powerplay","powerplaytime","realtime","savePercentage","scoretrailfirst","shootout","shottype","summary","summaryshooting"]}
TEAM_SORT_CANDIDATES=[
 [{"property":"points","direction":"DESC"},{"property":"wins","direction":"DESC"},{"property":"teamId","direction":"ASC"}],
 [{"property":"teamId","direction":"ASC"}]]

def current_season_id(now=None):
 d=now or datetime.now(timezone.utc); y=d.year if d.month>=8 else d.year-1
 return int(f"{y}{y+1}")

class NHLClient:
 def __init__(self,delay_s=.15,timeout_s=30): self.delay_s=delay_s; self.timeout_s=timeout_s
 def _get_json(self,url):
  last=None
  for attempt,wait in enumerate((0,5,15)):
   if wait: time.sleep(wait)
   req=urllib.request.Request(url,headers={"User-Agent":UA,"Accept":"application/json"})
   try:
    with urllib.request.urlopen(req,timeout=self.timeout_s) as r: return json.loads(r.read().decode("utf-8"))
   except urllib.error.HTTPError as e:
    body=e.read().decode("utf-8","replace")[:500]
    if e.code==400: raise RuntimeError(f"HTTP 400 (parametres) sur {url} :: {body}") from e
    if e.code not in (429,500,502,503,504) or attempt==2:
     raise RuntimeError(f"HTTP {e.code} sur {url} :: {body}") from e
    last=e
   except Exception as e:
    if attempt==2: raise
    last=e
  raise RuntimeError(f"echec apres retries: {last}")
 def stats_rest_page(self,endpoint,season_id,game_type=2,sort_obj=None,start=0,limit=100):
  sort_obj=sort_obj or [{"property":"playerId","direction":"ASC"}]
  params=[("isAggregate","false"),("isGame","false"),("sort",json.dumps(sort_obj,separators=(",",":"))),("start",str(start)),("limit",str(limit)),("cayenneExp",f"gameTypeId={game_type} and seasonId<={season_id} and seasonId>={season_id}")]
  return self._get_json(f"{STATS_BASE}/{endpoint}?"+urllib.parse.urlencode(params))
 def stats_rest_all(self,endpoint,season_id,game_type=2,sort_obj=None,page_size=100,sort_candidates=None):
  candidates=sort_candidates or [sort_obj or [{"property":"playerId","direction":"ASC"}]]
  rows=[]; start=0; total=None; chosen=None
  while True:
   page=None; last=None
   for cand in ([chosen] if chosen else candidates):
    try: page=self.stats_rest_page(endpoint,season_id,game_type,cand,start,page_size); chosen=cand; break
    except RuntimeError as e:
     last=e
     if "400" not in str(e) or chosen: raise
   if page is None: raise last
   data=page.get("data") or []; total=page.get("total",total); rows.extend(data)
   if not data or len(data)<page_size or (total is not None and len(rows)>=total): break
   start+=page_size; time.sleep(self.delay_s)
  return (rows,total,chosen) if sort_candidates else (rows,total)
 def web(self,path): return self._get_json(f"{WEB_BASE}/{path.lstrip('/')}")
 def skaters(self,season_id,game_type=2):
  rows,total=self.stats_rest_all("skater/summary",season_id,game_type)
  rt,rt_total=self.stats_rest_all("skater/realtime",season_id,game_type)
  by={x.get("playerId"):x for x in rt}; out=[]
  for row in rows:
   x=dict(row); r=by.get(row.get("playerId")) or {}
   for k in ("hits","hitsPer60","blockedShots","blockedShotsPer60","giveaways","giveawaysPer60","takeaways","takeawaysPer60","emptyNetGoals","emptyNetAssists","emptyNetPoints"):
    if k in r: x[k]=r[k]
   out.append(x)
  if total is not None and len(out)!=total: raise RuntimeError(f"skater/summary incomplet: {len(out)}/{total}")
  if rt_total is not None and len(rt)!=rt_total: raise RuntimeError(f"skater/realtime incomplet: {len(rt)}/{rt_total}")
  return out,{"summary_total":total,"realtime_total":rt_total,"merged":len(out)}
 def goalies(self,season_id,game_type=2): return self.stats_rest_all("goalie/summary",season_id,game_type)
 def teams(self,season_id,game_type=2):
  return self.stats_rest_all("team/summary",season_id,game_type,sort_candidates=TEAM_SORT_CANDIDATES,page_size=50)
 def standings(self): return self.web("standings/now").get("standings") or []
 def scoreboard(self,date_str):
  data=self.web(f"scoreboard/{date_str}"); out=[]
  for day in data.get("gamesByDate") or []:
   if day.get("date")!=date_str: continue
   for g in day.get("games") or []:
    out.append({"id":g.get("id"),"date":day["date"],"away":(g.get("awayTeam") or {}).get("abbrev"),"home":(g.get("homeTeam") or {}).get("abbrev"),"away_score":(g.get("awayTeam") or {}).get("score"),"home_score":(g.get("homeTeam") or {}).get("score"),"game_state":g.get("gameState"),"start_time_utc":g.get("startTimeUTC")})
  return out
 def roster(self,abbrev):
  data=self.web(f"roster/{abbrev}/current"); out=[]
  for group in ("forwards","defensemen","goalies"):
   for p in data.get(group) or []:
    out.append({"player_id":p.get("id"),"name":f"{(p.get('firstName') or {}).get('default','')} {(p.get('lastName') or {}).get('default','')}".strip(),"position":p.get("positionCode"),"sweater_number":p.get("sweaterNumber"),"shoots_catches":p.get("shootsCatches")})
  return out
 def game_landing(self,gid): return self.web(f"gamecenter/{gid}/landing")
 def game_play_by_play(self,gid): return self.web(f"gamecenter/{gid}/play-by-play")

def collect_reports(client,season_id,game_type=2):
 reports,index={},{}
 for group,names in REPORT_CATALOG.items():
  reports[group]={}
  for name in names:
   endpoint=f"{group}/{name}"; start=time.time()
   try:
    if group=="team": rows,total,sort=client.stats_rest_all(endpoint,season_id,game_type,sort_candidates=TEAM_SORT_CANDIDATES,page_size=50)
    else: rows,total=client.stats_rest_all(endpoint,season_id,game_type); sort=[{"property":"playerId","direction":"ASC"}]
    reports[group][name]={"total":total,"sort_used":sort,"data":rows}
    index[endpoint]={"status":"ok","rows":len(rows),"total":total,"duration_s":round(time.time()-start,2)}
   except Exception as e:
    reports[group][name]={"error":f"{type(e).__name__}: {e}"}
    index[endpoint]={"status":"error","error":str(e)[:300],"duration_s":round(time.time()-start,2)}
   time.sleep(client.delay_s)
 return reports,index

def player_game_log(client,player_id,season_id,game_type=2):
 return client.web(f"player/{int(player_id)}/game-log/{int(season_id)}/{int(game_type)}").get("gameLog") or []

def aggregate_boxscore(pbp):
 away=pbp.get("awayTeam") or {}; home=pbp.get("homeTeam") or {}; names={}
 for r in pbp.get("rosterSpots") or []:
  names[r.get("playerId")]=f"{(r.get('firstName') or {}).get('default','')} {(r.get('lastName') or {}).get('default','')}".strip() or None
 players={}
 def P(pid):
  if pid is None:return None
  return players.setdefault(pid,{"player_id":pid,"name":names.get(pid),"goals":0,"assists":0,"points":0,"shots":0,"missedShots":0,"blockedShots":0,"attempts":0,"hits":0,"giveaways":0,"takeaways":0,"faceoffWins":0,"faceoffLosses":0,"pim":0,"penaltiesDrawn":0,"shotsAgainst":0,"saves":0,"goalsAgainst":0,"shootoutGoals":0,"shootoutAttempts":0,"shootoutSaves":0})
 tg={away.get("id"):0,home.get("id"):0}; ts={away.get("id"):0,home.get("id"):0}; so=[]
 for play in pbp.get("plays") or []:
  d=play.get("details") or {}; typ=play.get("typeDescKey"); owner=d.get("eventOwnerTeamId")
  if (play.get("periodDescriptor") or {}).get("periodType")=="SO":
   if typ=="goal":
    x=P(d.get("scoringPlayerId"))
    if x:x["shootoutGoals"]+=1;x["shootoutAttempts"]+=1
    if owner is not None:so.append(owner)
   elif typ=="shot-on-goal":
    x=P(d.get("shootingPlayerId"))
    if x:x["shootoutAttempts"]+=1
    x=P(d.get("goalieInNetId"))
    if x:x["shootoutSaves"]+=1
   continue
  if typ=="goal":
   x=P(d.get("scoringPlayerId"))
   if x:x["goals"]+=1;x["points"]+=1;x["shots"]+=1;x["attempts"]+=1
   for k in ("assist1PlayerId","assist2PlayerId"):
    x=P(d.get(k))
    if x:x["assists"]+=1;x["points"]+=1
   x=P(d.get("goalieInNetId"))
   if x:x["shotsAgainst"]+=1;x["goalsAgainst"]+=1
   if owner in tg:tg[owner]+=1;ts[owner]+=1
  elif typ=="shot-on-goal":
   x=P(d.get("shootingPlayerId"))
   if x:x["shots"]+=1;x["attempts"]+=1
   x=P(d.get("goalieInNetId"))
   if x:x["shotsAgainst"]+=1;x["saves"]+=1
   if owner in ts:ts[owner]+=1
  elif typ=="missed-shot":
   x=P(d.get("shootingPlayerId"))
   if x:x["missedShots"]+=1;x["attempts"]+=1
  elif typ=="blocked-shot":
   x=P(d.get("blockingPlayerId"))
   if x:x["blockedShots"]+=1
   x=P(d.get("shootingPlayerId"))
   if x:x["attempts"]+=1
  elif typ=="hit":
   x=P(d.get("hittingPlayerId"))
   if x:x["hits"]+=1
  elif typ in ("giveaway","takeaway"):
   x=P(d.get("playerId"))
   if x:x["giveaways" if typ=="giveaway" else "takeaways"]+=1
  elif typ=="faceoff":
   x=P(d.get("winningPlayerId"))
   if x:x["faceoffWins"]+=1
   x=P(d.get("losingPlayerId"))
   if x:x["faceoffLosses"]+=1
  elif typ=="penalty":
   x=P(d.get("committedByPlayerId"))
   if x:x["pim"]+=int(d.get("duration") or 0)
   x=P(d.get("drawnByPlayerId"))
   if x:x["penaltiesDrawn"]+=1
 if so and so[-1] in tg:tg[so[-1]]+=1
 def side(t):
  return {"abbrev":t.get("abbrev"),"id":t.get("id"),"score_official":t.get("score"),"sog_official":t.get("sog"),"goals_agreges":tg.get(t.get("id"),0),"sog_agreges":ts.get(t.get("id"),0)}
 return {"game_id":pbp.get("id"),"away":side(away),"home":side(home),"plays_total":len(pbp.get("plays") or []),"players":sorted(players.values(),key=lambda x:(-x["points"],-x["shots"],str(x.get("name")))),"validation":{"goals_match":tg.get(away.get("id"))==away.get("score") and tg.get(home.get("id"))==home.get("score"),"sog_match":ts.get(away.get("id"))==away.get("sog") and ts.get(home.get("id"))==home.get("sog")}}

def collect_boxscores(client,date_str):
 out=[]
 for g in client.scoreboard(date_str):
  r={"game_id":g["id"],"date":g["date"],"away":g["away"],"home":g["home"],"game_state":g["game_state"]}
  if str(g["game_state"]).upper() in ("FINAL","OFF"):
   try:r["status"]="ok";r["boxscore"]=aggregate_boxscore(client.game_play_by_play(g["id"]))
   except Exception as e:r["status"]="error";r["error"]=f"{type(e).__name__}: {e}"
  else:r["status"]="not_started_or_live"
  out.append(r);time.sleep(client.delay_s)
 return out

def _per_game(row,field):
 gp=row.get("gamesPlayed") or 0; v=row.get(field)
 return round(v/gp,4) if gp and isinstance(v,(int,float)) else None

def to_app_map(skaters):
 out={}
 for r in skaters:
  pid=r.get("playerId")
  if pid is None:continue
  out[str(pid)]={"name":r.get("skaterFullName"),"team":r.get("teamAbbrevs"),"position":r.get("positionCode"),"games_played":r.get("gamesPlayed"),"perGame":{"g":_per_game(r,"goals"),"a":_per_game(r,"assists"),"pts":_per_game(r,"points"),"sh":_per_game(r,"shots"),"hits":_per_game(r,"hits"),"blocks":_per_game(r,"blockedShots")},"totals":{k:r.get(k) for k in ("goals","assists","points","shots","hits","blockedShots","plusMinus","penaltyMinutes")},"time_on_ice_per_game_sec":r.get("timeOnIcePerGame")}
 return out

def collect(season_id=None,game_type=2,rosters=False,date_str=None,all_reports=False,reports_dir=None,game_logs_top=0,boxscores=False):
 c=NHLClient(); season_id=int(season_id or current_season_id()); date_str=date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")
 sk,meta=c.skaters(season_id,game_type); go,gt=c.goalies(season_id,game_type); teams,tt,_=c.teams(season_id,game_type); standings=c.standings(); games=c.scoreboard(date_str)
 if len(teams)!=tt or len(go)!=gt or len(standings)!=32:raise RuntimeError(f"Collecte NHL incomplete: teams {len(teams)}/{tt}, goalies {len(go)}/{gt}, standings {len(standings)}/32")
 p={"updated_at":datetime.now(timezone.utc).isoformat(),"source":"NHL official — api.nhle.com/stats/rest (Cayenne) + api-web.nhle.com/v1","season_id":season_id,"game_type":game_type,"counts":{"skaters":len(sk),"skaters_summary_total":meta["summary_total"],"skaters_realtime_total":meta["realtime_total"],"goalies":len(go),"goalies_total":gt,"teams":len(teams),"teams_total":tt,"standings":len(standings),"schedule_games":len(games)},"teams":teams,"skaters":sk,"goalies":go,"standings":standings,"schedule":{"focused_date":date_str,"games":games},"app_map":to_app_map(sk)}
 if rosters:
  p["rosters"]={}
  for row in standings:
   raw=row.get("teamAbbrev"); ab=raw.get("default") if isinstance(raw,dict) else raw
   if ab:p["rosters"][ab]=c.roster(ab);time.sleep(c.delay_s)
 if all_reports:
  reports,index=collect_reports(c,season_id,game_type);p["reports_index"]=index;p["counts"]["reports_ok"]=sum(x["status"]=="ok" for x in index.values());p["counts"]["reports_total"]=len(index)
  if reports_dir:
   for group,reps in reports.items():
    folder=os.path.join(reports_dir,group);os.makedirs(folder,exist_ok=True)
    for name,data in reps.items():
     with open(os.path.join(folder,name+".json"),"w",encoding="utf-8") as f:json.dump({"endpoint":group+"/"+name,"season_id":season_id,"game_type":game_type,"updated_at":p["updated_at"],**data},f,ensure_ascii=False)
   with open(os.path.join(reports_dir,"index.json"),"w",encoding="utf-8") as f:json.dump({"updated_at":p["updated_at"],"reports":index},f,ensure_ascii=False,indent=2)
 if game_logs_top:
  p["game_logs"]={}
  for r in sorted(sk,key=lambda x:-(x.get("points") or 0))[:int(game_logs_top)]:
   pid=r.get("playerId")
   try:p["game_logs"][str(pid)]=player_game_log(c,pid,season_id,game_type)
   except Exception as e:p["game_logs"][str(pid)]={"error":f"{type(e).__name__}: {e}"}
   time.sleep(c.delay_s)
 if boxscores:p["boxscores"]=collect_boxscores(c,date_str)
 return p

def atomic_json(path,data):
 os.makedirs(os.path.dirname(os.path.abspath(path)),exist_ok=True); tmp=path+".tmp"
 with open(tmp,"w",encoding="utf-8") as f:json.dump(data,f,ensure_ascii=False,separators=(",",":"))
 os.replace(tmp,path)

def main():
 ap=argparse.ArgumentParser();ap.add_argument("--season",type=int);ap.add_argument("--game-type",type=int,default=2);ap.add_argument("--date");ap.add_argument("--rosters",action="store_true");ap.add_argument("--all-reports",action="store_true");ap.add_argument("--reports-dir",default="data/nhl_reports");ap.add_argument("--game-logs-top",type=int,default=0);ap.add_argument("--boxscores",action="store_true");ap.add_argument("--output",default="data/nhl_stats.json")
 a=ap.parse_args();p=collect(a.season,a.game_type,a.rosters,a.date,a.all_reports,a.reports_dir,a.game_logs_top,a.boxscores)
 if a.all_reports and p["counts"].get("reports_ok")!=50:raise SystemExit(f"Rapports incomplets: {p['counts'].get('reports_ok')}/50; fichiers existants conserves")
 atomic_json(a.output,p);print("OK",a.output,p["counts"],flush=True);return 0
if __name__=="__main__":raise SystemExit(main())
