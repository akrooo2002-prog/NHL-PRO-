import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
#!/usr/bin/env python3
"""Live acceptance test: 3 independent Playwright sessions against production collector."""
import json, os, sys, time
from datetime import datetime, timezone

ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from winamax_collector import Collector, TARGETS  # noqa: E402
PROOF=os.path.join(ROOT,"preuves","live_winamax_acceptance.json")
RAW=os.path.join(ROOT,"raw_runs","live_acceptance")
os.makedirs(os.path.dirname(PROOF),exist_ok=True)
os.makedirs(RAW,exist_ok=True)

def main():
    proof={"started_at":datetime.now(timezone.utc).isoformat(),"trials":[]}
    listing=Collector()
    try:
        now=int(time.time())
        metas=[m for m in listing.list_matches() if int(m.get("start_ts") or 0)>now+600]
    finally:
        listing.close()
    if not metas:
        proof.update(all_ok=False,error="Aucun match prématch avec début dans plus de 10 minutes.")
        json.dump(proof,open(PROOF,"w",encoding="utf-8"),ensure_ascii=False,indent=2)
        print(proof["error"]); return 2
    meta=metas[0]
    proof["match"]=meta
    print("Match testé:",meta.get("match_id"),meta.get("title"),flush=True)
    for trial in range(1,4):
        c=Collector()
        try:
            entries=c.collect([meta],{},os.path.join(RAW,f"trial_{trial}"))
            e=entries[0]
        finally:
            c.close()
        counts=e.get("counts") or {}
        result={"trial":trial,"at":datetime.now(timezone.utc).isoformat(),
                "status":e.get("markets_status"),"counts":counts,
                "raw_bets":e.get("raw_bets"),"raw_frames_correlated":e.get("raw_frames_correlated"),
                "outcomes":len(e.get("outcomes") or []),"error":e.get("error")}
        proof["trials"].append(result)
        print(result,flush=True)
    proof["all_ok"]=len(proof["trials"])==3 and all(
        t["status"]=="available" and all(int(t["counts"].get(k,0) or 0)>=20 for k in TARGETS)
        for t in proof["trials"])
    proof["finished_at"]=datetime.now(timezone.utc).isoformat()
    with open(PROOF,"w",encoding="utf-8") as f: json.dump(proof,f,ensure_ascii=False,indent=2)
    print("3 sessions fraîches:",sum(t["status"]=="available" for t in proof["trials"]),"/3")
    return 0 if proof["all_ok"] else 1

if __name__=="__main__":
    raise SystemExit(main())
