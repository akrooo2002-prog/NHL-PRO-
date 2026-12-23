#!/usr/bin/env python3
"""Download settled historical picks exposed by the NHL PRO Telegram Worker.

The archive is treated as a selected-pick sample, not a complete player/game universe.
No token or API key is required; the endpoint is public in the current project setup.
"""
import argparse
import datetime as dt
import json
import os
import urllib.request

DEFAULT_URL = "https://nhl-telegram-bot.akro-nhl-pronos.workers.dev/verifs"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--output", default="data/research_verified_picks.json")
    args = ap.parse_args()
    req = urllib.request.Request(args.url, headers={
        "User-Agent": "NHL-PRO-Calibration-Lab/1.0",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    picks = payload.get("picks") if isinstance(payload, dict) else None
    if not isinstance(picks, list):
        raise SystemExit("Endpoint inattendu : champ 'picks' absent ou non-list.")
    normalized, ignored = [], 0
    for row in picks:
        if not isinstance(row, dict):
            ignored += 1
            continue
        day = str(row.get("jour") or row.get("date") or "")[:10]
        market = str(row.get("mk") or row.get("market") or "")
        prob = row.get("prob")
        hit = row.get("hit")
        try:
            prob = float(prob)
            if len(day) != 10 or not market or hit not in (True, False, 0, 1) or not 0 <= prob <= 1:
                raise ValueError()
        except (TypeError, ValueError):
            ignored += 1
            continue
        normalized.append({
            "date": day, "market": market, "prob": prob, "hit": int(hit),
            "player_id": row.get("id") or row.get("joueurId"),
            "player": row.get("joueur") or row.get("name"),
            "game_id": row.get("matchId") or row.get("match"),
            "source": "telegram_worker_verified_picks",
        })
    normalized.sort(key=lambda x: (x["date"], x["market"], str(x.get("player_id") or "")))
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    report = {
        "metadata": {
            "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "source": args.url,
            "rows_received": len(picks),
            "rows_usable": len(normalized),
            "rows_ignored": ignored,
            "warning": (
                "Archive des picks effectivement sélectionnés et vérifiés par le bot; "
                "ce n'est pas l'univers complet des joueurs/matchs. Risque de biais de sélection. "
                "Ne pas présenter ces résultats comme une validation exhaustive du modèle."
            ),
        },
        "picks": normalized,
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps(report["metadata"], ensure_ascii=False))


if __name__ == "__main__":
    main()
