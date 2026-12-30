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
    try:
        listing=Collector()
        try:
            now=int(time.time())
            metas=[m for m in listing.list_matches() if int(m.get("start_ts") or 0)>now+600]
        finally:
            listing.close()
    except Exception as exc:
        proof.update(all_ok=False,stage="initial_catalogue",error=type(exc).__name__+": "+str(exc))
        with open(PROOF,"w",encoding="utf-8") as fh: json.dump(proof,fh,ensure_ascii=False,indent=2)
        print("LIVE ACCEPTANCE BLOCKED:",proof["error"]); return 3
    if not metas:
        proof.update(all_ok=False,error="Aucun match prématch avec début dans plus de 10 minutes.")
        json.dump(proof,open(PROOF,"w",encoding="utf-8"),ensure_ascii=False,indent=2)
        print(proof["error"]); return 2

    # Sonde indépendante : choisir une rencontre où les six marchés sont réellement publiés.
    try:
        probe=Collector()
        try:
            probed=probe.collect(metas,{},os.path.join(RAW,"probe"))
        finally:
            probe.close()
    except Exception as exc:
        proof.update(all_ok=False,stage="prematch_probe",error=type(exc).__name__+": "+str(exc))
        with open(PROOF,"w",encoding="utf-8") as fh: json.dump(proof,fh,ensure_ascii=False,indent=2)
        print("LIVE ACCEPTANCE BLOCKED:",proof["error"]); return 4
    candidates=[]
    for entry in probed:
        counts=entry.get("counts") or {}
        if entry.get("markets_status")=="available" and all(int(counts.get(k,0) or 0)>=20 for k in TARGETS):
            candidates.append(entry)
    if not candidates:
        proof.update(all_ok=False,error="Aucun match prématch ne fournit les six marchés avec au moins 20 joueurs.",
                     probe=[{"match_id":e.get("match_id"),"status":e.get("markets_status"),"counts":e.get("counts")} for e in probed])
        json.dump(proof,open(PROOF,"w",encoding="utf-8"),ensure_ascii=False,indent=2)
        print(proof["error"]); return 2
    selected=candidates[0]
    meta=next((m for m in metas if str(m.get("match_id"))==str(selected.get("match_id"))),None)
    if not meta:
        proof.update(all_ok=False,error="Métadonnées du match sélectionné introuvables.")
        json.dump(proof,open(PROOF,"w",encoding="utf-8"),ensure_ascii=False,indent=2)
        return 2
    proof["match"]=meta
    proof["probe"]={"status":selected.get("markets_status"),"counts":selected.get("counts")}
    print("Match testé:",meta.get("match_id"),meta.get("title"),flush=True)

    for trial in range(1,4):
        if trial > 1:
            time.sleep(10)  # cooldown entre deux sessions navigateur distinctes
        c=Collector()
        try:
            try:
                # Répéter la séquence réelle de production dans chaque session fraîche.
                session_metas=c.list_matches()
                current=next((m for m in session_metas if str(m.get("match_id"))==str(meta["match_id"])),None)
                if not current:
                    raise RuntimeError("Match absent du catalogue de cette session fraîche")
                entries=c.collect([current],{},os.path.join(RAW,f"trial_{trial}"))
                e=entries[0]
            except Exception as exc:
                raw_trial=os.path.join(RAW,f"trial_{trial}")
                os.makedirs(raw_trial,exist_ok=True)
                with open(os.path.join(raw_trial,"session_error.json"),"w",encoding="utf-8") as fh:
                    json.dump({"match_id":meta["match_id"],"error":type(exc).__name__+": "+str(exc),
                               "websocket_urls":getattr(c,"ws_urls",[]),
                               "frames_received":len(getattr(c,"frames",[])),
                               "frame_samples":[str(x)[:1200] for x in getattr(c,"frames",[])[-8:]]},
                              fh,ensure_ascii=False,indent=2)
                e={"markets_status":"session_failed","counts":{},"error":type(exc).__name__+": "+str(exc)}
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
