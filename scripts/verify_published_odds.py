#!/usr/bin/env python3
"""Verify the exact Winamax JSON served by Cloudflare Pages after deployment."""
import collections, json, sys, time, urllib.request

BASE="https://refonte-apple-sports-pages.nhl-pro-site.pages.dev"
SUMMARY_TARGETS=["1 passe ou plus","2 passes ou plus","3 passes ou plus",
                 "1 point ou plus","2 points ou plus","3 points ou plus"]
ALL_TARGETS=SUMMARY_TARGETS+[
    "Buteur","2 buts ou plus","3 buts ou plus",
    "1er tiers-temps - Buteur","2e tiers-temps - Buteur","3e tiers-temps - Buteur",
    "Buteur et son equipe gagne","Duo buteurs","Trio buteurs",
    "Chaque joueur marque","Double chance buteur","Triple chance buteur"
]

def fetch(url, attempts=6):
    last=None
    for attempt in range(attempts):
        try:
            req=urllib.request.Request(url,headers={"Cache-Control":"no-cache","Pragma":"no-cache","User-Agent":"NHL-PRO-deploy-check/1.0"})
            with urllib.request.urlopen(req,timeout=30) as response:
                if response.status != 200: raise RuntimeError(f"HTTP {response.status}")
                return response.read()
        except Exception as exc:
            last=exc
            if attempt+1<attempts: time.sleep(10)
    raise RuntimeError(f"Published URL unavailable after {attempts} attempts: {last}")

def main():
    app=fetch(BASE+"/?verify="+str(int(time.time())))
    if not app: raise RuntimeError("Published app returned an empty response")
    raw=fetch(BASE+"/data/winamax_nhl_odds.json?verify="+str(int(time.time())))
    data=json.loads(raw)
    outcomes=data.get("outcomes") or []
    summary=data.get("summary") or {}
    actual=collections.Counter(str(x.get("target")) for x in outcomes if isinstance(x,dict))
    missing=[t for t in SUMMARY_TARGETS if t not in summary]
    mismatches={t:{"published":int(summary.get(t,0) or 0),"actual":actual.get(t,0)}
                for t in SUMMARY_TARGETS if int(summary.get(t,0) or 0)!=actual.get(t,0)}
    if missing: raise RuntimeError("Published JSON missing target counters: "+", ".join(missing))
    if mismatches: raise RuntimeError("Published JSON counters differ from outcomes: "+json.dumps(mismatches,ensure_ascii=False))
    empty=[t for t in ALL_TARGETS if actual.get(t,0)<=0]
    if empty: raise RuntimeError("Published JSON has zero priced selections for: "+", ".join(empty))
    if not outcomes: raise RuntimeError("Published JSON contains zero priced outcomes")
    matches=data.get("matches") or []
    if not matches: raise RuntimeError("Published JSON contains no match status records")
    ids=[str(m.get("match_id")) for m in matches if m.get("match_id")]
    if len(ids)!=len(set(ids)): raise RuntimeError("Duplicate match IDs in published JSON")
    status=data.get("collection_status","legacy")
    print("PUBLISHED WINAMAX JSON VERIFIED")
    print("updated_at:",data.get("updated_at"),"collection_status:",status)
    print("matches:",len(matches),"priced_outcomes:",len(outcomes))
    for target in ALL_TARGETS: print(f"{target}: {actual.get(target,0)}")
    if status=="stale":
        print("WARNING: published snapshot is intentionally preserved from the last successful Winamax collection.")
        print("last_attempt_at:",data.get("last_attempt_at"),"error:",data.get("collection_error"))
    return 0

if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as exc:
        print("PUBLISHED DATA VERIFICATION FAILED:",type(exc).__name__+":",exc,file=sys.stderr)
        raise SystemExit(1)
