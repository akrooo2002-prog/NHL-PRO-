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
    # Test every match using the shared tournament snapshot; no detail-page navigation.
    sample = matches
    rows = []
    for index, match in enumerate(sample, 1):
        print(f"CATALOG_MARKETS {index}/{len(sample)}: {match.get('title') or match['match_id']}", flush=True)
        rows.extend(scraper.fetch_match_markets(match["match_id"]))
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
        raise SystemExit("FAIL: tournament snapshot returned no priced player markets")
    print("PASS: browser-backed tournament snapshot returned priced player markets", flush=True)

if __name__ == "__main__":
    main()
