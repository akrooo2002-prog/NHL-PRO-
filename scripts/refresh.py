#!/usr/bin/env python3
"""Rafraîchit les cotes Winamax avec isolation par match et preuves brutes."""
import json, sys
from datetime import datetime, timezone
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

def main():
    old=load_previous()
    c=Collector()
    try:
        metas=c.list_matches()
        if not metas: raise RuntimeError("Catalogue NHL vide : ancien JSON conservé.")
        entries=c.collect(metas,old,str(RAW))
    finally: c.close()
    flat=[]
    for m in entries:
        for r in m.get("outcomes") or []:
            x=dict(r); x.update(match_id=str(m["match_id"]),match=m.get("title"),
                start_ts=m.get("start_ts"),fetched_at=m.get("fetched_at"))
            x.setdefault("selection",x.get("player")); flat.append(x)
    if not flat: raise RuntimeError("Aucune cote tarifée (même après persistance) : ancien JSON conservé.")
    summary={t:sum(r.get("target")==t for r in flat) for t in TARGETS}
    payload={"updated_at":datetime.now(timezone.utc).isoformat(),"source":"Winamax",
             "matches":entries,"outcomes":flat,"summary":summary}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    tmp=OUT.with_suffix(".json.tmp"); tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf-8"); tmp.replace(OUT)
    print("COMPTEURS RÉELS DU JSON GLOBAL")
    for t in TARGETS: print(f"  {t}: {summary[t]}")
    print(f"OK: {len(flat)} cotes tarifées, {len(entries)} matchs -> {OUT}")
    return 0
if __name__=="__main__": raise SystemExit(main())
