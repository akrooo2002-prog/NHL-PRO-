#!/usr/bin/env python3
"""Read-only end-to-end check of the browser-backed NHL scraper."""
import json
import time
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collections import Counter
import winamax_nhl as scraper

def main():
    matches = scraper.list_nhl_matches()
    if not matches:
        raise SystemExit("FAIL: no NHL match returned by tournament snapshot")
    now = time.time()
    upcoming = [m for m in matches if m.get("start_ts") and float(m["start_ts"]) > now]
    sample = (upcoming or matches)[:3]
    rows = []
    for index, match in enumerate(sample, 1):
        print(f"DETAIL {index}/{len(sample)}: {match.get('title') or match['match_id']}", flush=True)
        try:
            rows.extend(scraper.fetch_match_markets(match["match_id"]))
        except Exception as exc:
            print(f"DETAIL_ERROR {match['match_id']}: {type(exc).__name__}: {exc}", flush=True)
    priced = [r for r in rows if r.get("odds") is not None]
    counts = Counter(r.get("target") for r in priced)
    report = {
        "matches_found": len(matches),
        "matches_tested": [m["match_id"] for m in sample],
        "market_rows": len(rows),
        "priced_rows": len(priced),
        "markets": dict(counts),
        "sample": priced[:100],
    }
    with open("winamax-integrated-test.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("INTEGRATED_RESULT=" + json.dumps(report, ensure_ascii=False), flush=True)
    if not priced:
        raise SystemExit("FAIL: match pages returned no priced player markets")
    print("PASS: browser-backed catalog and match detail retrieval returned priced markets", flush=True)

if __name__ == "__main__":
    main()
