#!/usr/bin/env python3
"""Winamax NHL props collector: isolated match requests, raw traces, snapshots."""
from __future__ import annotations
import json, os, re, time, uuid
from datetime import datetime, timezone

URL="https://www.winamax.fr/paris-sportifs/"
TARGETS=["1 passe ou plus","2 passes ou plus","3 passes ou plus","1 point ou plus","2 points ou plus","3 points ou plus"]
LABELS={(9267,"1"):TARGETS[0],(9267,"2"):TARGETS[1],(9267,"3"):TARGETS[2],
        (969,"1"):TARGETS[3],(969,"2"):TARGETS[4],(969,"3"):TARGETS[5]}

def as_int(v):
    try: return int(v)
    except (TypeError,ValueError): return None

def parse(raw, meta):
    bets=raw.get("bets") or {}; outs=raw.get("outcomes") or {}; odds=raw.get("odds") or {}; comps=raw.get("competitors") or {}
    rows=[]
    for b in bets.values():
        if not isinstance(b,dict): continue
        mid=as_int(b.get("marketId")); name=str(b.get("betTypeName") or b.get("betTitle") or "")
        special=str(b.get("specialBetValue") or "")
        m=re.search(r"(?:total|value)\s*=\s*([123])",special,re.I) or re.search(r":\s*([123])\s*(?:ou plus|\+)",name,re.I)
        if not m or mid not in (9267,969):
            if re.search(r"passes decisives du joueur",name,re.I): mid=9267
            elif re.search(r"points du joueur",name,re.I): mid=969
            else: continue
        target=LABELS.get((mid,m.group(1)))
        if not target: continue
        for oid in b.get("outcomes") or []:
            o=outs.get(str(oid),outs.get(oid,{})) or {}; price=odds.get(str(oid),odds.get(oid))
            if not isinstance(o,dict) or not isinstance(price,(int,float)) or isinstance(price,bool): continue
            comp=comps.get(str(o.get("competitorId"))) or {}
            rows.append({"target":target,"market_id":mid,"bet_type":as_int(b.get("betType")),
              "bet_id":b.get("betId"),"special_bet_value":b.get("specialBetValue"),
              "market_name":name,"player":o.get("label"),"selection":o.get("label"),
              "player_id":o.get("playerId"),"sr_player_id":o.get("srPlayerId"),
              "team":o.get("team"),"team_name":comp.get("name") if isinstance(comp,dict) else None,
              "odds":float(price),"available":o.get("available"),"match_id":str(meta["match_id"])})
    return rows


def merge_six_markets(existing_rows, six_rows):
    """Merge the six canonical props without duplicating rows whose IDs differ only by type.

    Winamax sometimes serializes marketId/betId as strings while the dedicated
    parser normalizes marketId to int. Normalize both sides before comparing.
    """
    rows=list(existing_rows)
    keys={(as_int(r.get("market_id")),str(r.get("bet_id")),r.get("target"),r.get("player"))
          for r in rows}
    for r in six_rows:
        key=(as_int(r.get("market_id")),str(r.get("bet_id")),r.get("target"),r.get("player"))
        if key not in keys:
            rows.append(r)
            keys.add(key)
    return rows

def decode(payload):
    s=payload.decode("utf-8","ignore") if isinstance(payload,(bytes,bytearray)) else str(payload)
    s=s.strip()
    while s and s[0].isdigit(): s=s[1:]
    i=s.find("[")
    if i<0: return None
    try: a=json.loads(s[i:])
    except Exception: return None
    return a[1] if isinstance(a,list) and len(a)>1 and a[0]=="m" and isinstance(a[1],dict) else None


PREMARKET_BET_COUNT_MIN=30
PREMARKET_BET_COUNT_MAX=50

def classify_market_status(counts, raw_bets, start_ts, now_ts):
    """Classify publication state without treating the 24h boundary as absolute."""
    missing=[t for t in TARGETS if as_int(counts.get(t)) is None or as_int(counts.get(t)) < 1]
    if not missing:
        return "available", missing
    if isinstance(start_ts,(int,float)) and start_ts <= now_ts:
        return "live_props_removed", missing
    has_any_six_market=any(as_int(counts.get(t)) and as_int(counts.get(t)) > 0 for t in TARGETS)
    raw_count=as_int(raw_bets)
    # Winamax's pre-publication catalogue is typically ~42 bets. It can persist
    # just under 24h before puck drop, so use the catalogue signature as well as time.
    if (not has_any_six_market and raw_count is not None
            and PREMARKET_BET_COUNT_MIN <= raw_count <= PREMARKET_BET_COUNT_MAX):
        return "props_not_published_yet", missing
    if isinstance(start_ts,(int,float)) and start_ts-now_ts > 86400:
        return "props_not_published_yet", missing
    return "partial_missing:"+",".join(missing), missing

class Collector:
    def __init__(self):
        from playwright.sync_api import sync_playwright
        self.pw=sync_playwright().start()
        self.browser=self.pw.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage","--disable-gpu"])
        self.ctx=self.browser.new_context(locale="fr-FR",timezone_id="Europe/Paris")
        self.ctx.add_init_script("""
          window.__wsList=[]; const Native=window.WebSocket;
          window.WebSocket=function(...a){const w=new Native(...a);window.__wsList.push(w);return w};
          window.WebSocket.prototype=Native.prototype;
          ['OPEN','CONNECTING','CLOSING','CLOSED'].forEach(k=>window.WebSocket[k]=Native[k]);
        """)
        self.page=self.ctx.new_page(); self.frames=[]; self.ws_urls=[]
        def attach(ws):
            self.ws_urls.append(ws.url)
            ws.on("framereceived",lambda frame:self.frames.append(frame))
        self.page.on("websocket",attach)
        r=self.page.goto(URL,wait_until="domcontentloaded",timeout=90000)
        if r and r.status==403: raise RuntimeError("Winamax HTTP 403 (accès refusé)")
        self.wait_open()
    def close(self):
        try:self.browser.close()
        finally:self.pw.stop()
    def wait_open(self):
        end=time.monotonic()+30
        while time.monotonic()<end:
            if self.page.evaluate("()=>window.__wsList.some(w=>w.readyState===1)"):
                return
            self.page.wait_for_timeout(500)
        # Le socket peut avoir été fermé par le site : recharge unique,
        # puis nouvelle attente bornée (pas de retry infini).
        self.page.goto(URL,wait_until="domcontentloaded",timeout=90000)
        end=time.monotonic()+30
        while time.monotonic()<end:
            if self.page.evaluate("()=>window.__wsList.some(w=>w.readyState===1)"):
                return
            self.page.wait_for_timeout(500)
        raise TimeoutError("WebSocket Winamax non ouvert après rechargement unique")
    def request(self,route):
        # Le site peut conserver un ancien socket ouvert pendant qu'un nouveau
        # prend le relais. On envoie toujours sur le socket ouvert le plus récent.
        for attempt in range(1,4):
            if not self.page.evaluate("()=>window.__wsList.some(w=>w.readyState===1)"):
                self.wait_open()
            rid=str(uuid.uuid4()); start=len(self.frames)
            sent=self.page.evaluate("""([route,rid])=>{
              // Utiliser le premier socket ouvert, comme le collecteur de référence validé.
              // Le dernier socket peut être une connexion secondaire sans abonnement Socket.IO.
              const w=window.__wsList.find(x=>x.readyState===1)||null;
              if(!w)return false;
              w.send('42'+JSON.stringify(['m',{route,requestId:rid,language:'FR'}]));
              return true
            }""",[route,rid])
            if not sent:
                if attempt<3:
                    self.page.goto(URL,wait_until="domcontentloaded",timeout=90000)
                    self.wait_open()
                    continue
                raise RuntimeError("WebSocket fermé avant envoi "+route)
            merged={k:{} for k in ("bets","outcomes","odds","matches","competitors","players","tournaments")}
            seen=0; last=0; pos=start; deadline=time.monotonic()+45
            while time.monotonic()<deadline:
                new=self.frames[pos:]; pos=len(self.frames)
                for frame in new:
                    d=decode(frame)
                    if not d or d.get("requestId")!=rid: continue
                    seen+=1; last=time.monotonic()
                    for k in merged:
                        if isinstance(d.get(k),dict): merged[k].update(d[k])
                if seen and time.monotonic()-last>=2: break
                self.page.wait_for_timeout(250)
            if seen:
                merged["_frames_correlated"]=seen
                merged["_attempts"]=attempt
                return merged
            samples=[str(x)[:1200] for x in self.frames[-8:]]
            print(f"[WS-DIAG] route={route} attempt={attempt}/3 urls={self.ws_urls} frames_total={len(self.frames)} samples={samples}",flush=True)
            if attempt<3:
                # Renouveler la session Socket.IO avant une nouvelle demande ;
                # chaque essai utilise un requestId neuf pour éviter les réponses tardives.
                self.page.goto(URL,wait_until="domcontentloaded",timeout=90000)
                self.wait_open()
        raise TimeoutError("Aucune trame corrélée pour "+route+" après 3 tentatives")
    def list_matches(self):
        d=self.request("tournament:142"); out=[]
        for key,m in (d.get("matches") or {}).items():
            if isinstance(m,dict) and str(m.get("tournamentId"))=="142" and m.get("competitor1Name") and m.get("competitor2Name"):
                out.append({"match_id":str(m.get("matchId") or key),"title":m.get("title"),"start_ts":m.get("matchStart")})
        return sorted(out,key=lambda x:x.get("start_ts") or 0)
    def collect(self,metas,previous,raw_dir):
        now=time.time(); entries=[]
        os.makedirs(raw_dir,exist_ok=True)
        for meta in metas:
            mid=str(meta["match_id"]); prev=previous.get(mid); fetched=datetime.now(timezone.utc).isoformat()
            e={**meta,"match_id":mid,"fetched_at":fetched,"outcomes":[],"counts":{}}
            try:
                raw=self.request("match:"+mid)
                with open(os.path.join(raw_dir,"raw_match_"+mid+".json"),"w",encoding="utf-8") as f: json.dump(raw,f,ensure_ascii=False)
                six_rows=parse(raw,meta)
                # Le parseur historique reste la source des autres marchés joueurs
                # (Buteur, 2+/3+ buts, périodes, etc.). On ne doit pas les faire
                # disparaître en corrigeant les six marchés passes/points.
                from winamax_nhl import _rows_from_catalog, dedupe
                rows=merge_six_markets(dedupe(_rows_from_catalog(mid,raw)),six_rows)
                counts={t:sum(r["target"]==t for r in six_rows) for t in TARGETS}
                e.update(raw_bets=len(raw.get("bets") or {}),raw_frames_correlated=raw.get("_frames_correlated"),counts=counts)
                start=meta.get("start_ts")
                status,missing=classify_market_status(counts,e.get("raw_bets"),start,now)
                e["markets_status"]=status
                e["outcomes"]=rows
                if status in ("live_props_removed","props_not_published_yet") and prev and prev.get("outcomes"):
                    e.update(outcomes=prev["outcomes"],kept_previous_fetched_at=prev.get("fetched_at"))
                elif status.startswith("partial_missing:") and prev and prev.get("outcomes") and not rows:
                    e.update(markets_status="collection_failed_kept_previous",outcomes=prev["outcomes"],kept_previous_fetched_at=prev.get("fetched_at"))
            except Exception as ex:
                e["error"]=type(ex).__name__+": "+str(ex)
                # Même un échec produit une trace exploitable dans l'artefact du run.
                try:
                    with open(os.path.join(raw_dir,"raw_match_"+mid+".json"),"w",encoding="utf-8") as f:
                        json.dump({"match_id":mid,"route":"match:"+mid,"collection_error":e["error"],
                                   "captured_at":datetime.now(timezone.utc).isoformat(),
                                   "websocket_urls":self.ws_urls,"frames_received":len(self.frames),
                                   "frame_samples":[str(x)[:1200] for x in self.frames[-8:]]},f,ensure_ascii=False)
                except OSError: pass
                if prev and prev.get("outcomes"): e.update(markets_status="collection_failed_kept_previous",outcomes=prev["outcomes"],kept_previous_fetched_at=prev.get("fetched_at"))
                else:e["markets_status"]="collection_failed_no_previous"
            print(f"[{e.get('markets_status')}] {mid} raw_bets={e.get('raw_bets')} counts={e.get('counts')} outcomes={len(e['outcomes'])}",flush=True)
            entries.append(e)
        return entries
