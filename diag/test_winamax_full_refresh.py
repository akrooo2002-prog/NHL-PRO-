from __future__ import annotations
import json, time
from datetime import datetime, timezone
from winamax_nhl import refresh_odds

p = refresh_odds(progress=True)
rows = p.get('outcomes') or []
matches = p.get('matches') or []
markets = sorted({str(r.get('market') or '') for r in rows})
print('TOTAL_MATCHES', len(matches), flush=True)
print('TOTAL_PRICED_OUTCOMES', len(rows), flush=True)
print('UNIQUE_MARKETS', len(markets), flush=True)
for needle in ('points du joueur : 1 ou plus', 'points du joueur : 2 ou plus', 'passes décisives du joueur : 1 ou plus', 'passes décisives du joueur : 2 ou plus', 'Buteur'):
    found = [r for r in rows if str(r.get('market') or '').lower() == needle.lower()]
    print('CHECK', needle, 'rows=', len(found), 'priced=', sum(r.get('odds') is not None for r in found), flush=True)
    if needle.lower() in ('points du joueur : 1 ou plus', 'points du joueur : 2 ou plus', 'passes décisives du joueur : 1 ou plus', 'passes décisives du joueur : 2 ou plus') and not found:
        raise SystemExit('Marché joueur obligatoire absent: ' + needle)
if not rows or not any(r.get('odds') is not None for r in rows):
    raise SystemExit('Aucune cote réelle récupérée')
print('FULL_REFRESH_VALIDATED', datetime.now(timezone.utc).isoformat(), flush=True)
