#!/usr/bin/env python3
"""Rafraîchit les cotes Winamax avec isolation par match et preuves brutes."""
import json, sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from winamax_collector import Collector, TARGETS

OUT=ROOT/"data/winamax_nhl_odds.json"
RAW=ROOT/"raw_runs"

def load_previous():
    if not OUT.exists(): return {}
    try: p=json.loads(OUT.read_text(encoding="utf-8"))
    except Exception: return {}
    old={}
    for m in p.get("matches") or []:
        if isinstance(m,dict) and m.get("match_id"): old[str(m["match_id"])]=dict(m)
    for m in old.values():
        if not m.get("outcomes"):
            m["outcomes"]=[r for r in p.get("outcomes") or [] if str(r.get("match_id"))==str(m["match_id"])]
            m.setdefault("fetched_at",p.get("updated_at"))
    return old

def read_existing_payload():
    if not OUT.exists(): return {}
    try: return json.loads(OUT.read_text(encoding="utf-8"))
    except Exception: return {}

def write_payload(payload):
    OUT.parent.mkdir(parents=True,exist_ok=True)
    tmp=OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(OUT)

def journee(ts):
    """Soirée NHL à laquelle appartient un instant : elle change à 10 h, heure de Paris."""
    return (datetime.fromtimestamp(ts,ZoneInfo("Europe/Paris"))-timedelta(hours=10)).date().isoformat()

def figer(entries,old,now):
    """Un match commencé garde ses cotes d'avant-match, même retiré par Winamax."""
    out=[]
    for m in entries:
        prev=old.get(str(m["match_id"]))
        commence=(m.get("start_ts") or now+1)<=now
        out.append(prev if commence and prev and prev.get("outcomes") else m)
    vus={str(m["match_id"]) for m in out}
    out+=[m for k,m in old.items() if k not in vus and m.get("outcomes")
          and now-36*3600<(m.get("start_ts") or 0)<=now]
    return out

def soiree_complete(entries,now):
    """Vrai si tous les matchs de la soirée encore à jouer ont toutes leurs cotes."""
    soir=[m for m in entries if m.get("start_ts") and journee(m["start_ts"])==journee(now)]
    def complet(m):
        rows=m.get("outcomes") or []
        return {*TARGETS,"Buteur"}<={r.get("target") for r in rows}
    a_venir=[m for m in soir if m["start_ts"]>now]
    return bool(a_venir) and all(complet(m) for m in a_venir)

def main():
    existing=read_existing_payload()
    now=datetime.now(timezone.utc).timestamp()
    if existing.get("journee_complete")==journee(now):
        RAW.mkdir(parents=True,exist_ok=True)
        (RAW/"cotes_figees.json").write_text(json.dumps({"journee":journee(now),
            "updated_at":existing.get("updated_at")}),encoding="utf-8")
        print("Cotes complètes pour la soirée : aucune nouvelle collecte avant demain 10 h (Paris).")
        return 0
    old=load_previous()
    c=None
    try:
        c=Collector()
        metas=c.list_matches()
        if not metas: raise RuntimeError("Catalogue NHL vide.")
        entries=c.collect(metas,old,str(RAW))
    except Exception as exc:
        # Une indisponibilité globale du bookmaker ne doit pas annuler le
        # refresh NHL ni effacer les dernières cotes publiées.
        if not existing.get("outcomes"):
            raise RuntimeError("Winamax indisponible et aucun snapshot antérieur exploitable: "+str(exc)) from exc
        stale=dict(existing)
        stale["collection_status"]="stale"
        stale["last_attempt_at"]=datetime.now(timezone.utc).isoformat()
        stale["collection_error"]=type(exc).__name__+": "+str(exc)
        RAW.mkdir(parents=True,exist_ok=True)
        (RAW/"global_error.json").write_text(json.dumps({
            "attempted_at":stale["last_attempt_at"],"error":stale["collection_error"],
            "preserved_snapshot_updated_at":stale.get("updated_at"),
            "preserved_outcomes":len(stale.get("outcomes") or [])
        },ensure_ascii=False,indent=2),encoding="utf-8")
        write_payload(stale)
        print("WARNING: Winamax indisponible; ancien snapshot conservé, site NHL peut continuer.")
        print("  dernière collecte:",stale.get("updated_at"),"| erreur:",stale["collection_error"])
        return 0
    finally:
        if c is not None: c.close()
    entries=figer(entries,old,now)
    flat=[]
    for m in entries:
        for r in m.get("outcomes") or []:
            x=dict(r); x.update(match_id=str(m["match_id"]),match=m.get("title"),
                start_ts=m.get("start_ts"),fetched_at=m.get("fetched_at"))
            x.setdefault("selection",x.get("player")); flat.append(x)
    if not flat: raise RuntimeError("Aucune cote tarifée (même après persistance) : ancien JSON conservé.")
    summary={t:sum(r.get("target")==t for r in flat) for t in TARGETS}
    payload={"updated_at":datetime.now(timezone.utc).isoformat(),"last_attempt_at":datetime.now(timezone.utc).isoformat(),
             "collection_status":"fresh","collection_error":None,"source":"Winamax",
             "matches":entries,"outcomes":flat,"summary":summary,
             "journee_complete":journee(now) if soiree_complete(entries,now) else None}
    write_payload(payload)
    print("COMPTEURS RÉELS DU JSON GLOBAL")
    for t in TARGETS: print(f"  {t}: {summary[t]}")
    print(f"OK: {len(flat)} cotes tarifées, {len(entries)} matchs -> {OUT}")
    return 0
if __name__=="__main__": raise SystemExit(main())
