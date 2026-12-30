#!/usr/bin/env python3
"""Three fresh-session live checks for the six Winamax NHL player props."""
import json
import os
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from winamax_nhl import _browser_socketio_requests, _rows_from_catalog, list_nhl_matches

TARGETS = ("1 passe ou plus", "2 passes ou plus", "3 passes ou plus",
           "1 point ou plus", "2 points ou plus", "3 points ou plus")

def main():
    now = time.time()
    matches = list_nhl_matches()
    candidates = [m for m in matches if isinstance(m.get("start_ts"), (int, float))
                  and now + 600 < m["start_ts"] <= now + 24 * 3600]
    if not candidates:
        print("BLOCKED: aucun match dans la fenêtre prematch (10 min à 24 h).")
        return 2
    meta = candidates[0]
    proof = {"match": meta, "trials": []}
    for trial in range(1, 4):
        raw_dir = os.path.join("raw_runs", "live_trial_" + str(trial))
        payloads = _browser_socketio_requests(["match:" + str(meta["match_id"])],
                                               timeout_ms=45000, raw_dir=raw_dir)
        raw = payloads["match:" + str(meta["match_id"])]
        if raw.get("_collection_error"):
            counts = {t: 0 for t in TARGETS}
            error = raw["_collection_error"]
        else:
            rows = _rows_from_catalog(str(meta["match_id"]), raw)
            counts = {t: sum(1 for r in rows if r.get("target") == t) for t in TARGETS}
            error = None
        record = {"trial": trial, "at": datetime.now(timezone.utc).isoformat(),
                  "raw_bets": len(raw.get("bets") or []),
                  "counts": counts, "error": error}
        proof["trials"].append(record)
        print("LIVE", trial, "raw_bets=", record["raw_bets"], "counts=", counts,
              "error=", error, flush=True)
        if trial < 3:
            time.sleep(2)
    proof["all_ok"] = all(not t["error"] and all(t["counts"][k] >= 20 for k in TARGETS)
                          for t in proof["trials"])
    os.makedirs("raw_runs", exist_ok=True)
    with open("raw_runs/live_three_session_proof.json", "w", encoding="utf-8") as fh:
        json.dump(proof, fh, ensure_ascii=False, indent=2)
    return 0 if proof["all_ok"] else 3

if __name__ == "__main__":
    raise SystemExit(main())
