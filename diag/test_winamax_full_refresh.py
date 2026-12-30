from __future__ import annotations
import json, time
from datetime import datetime, timezone
from winamax_nhl import refresh_odds

p = refresh_odds(progress=True)
rows = p.get('outcomes') or []
matches = p.get('matches') or []
markets = sorted({str(r.get('market') or '') for r in rows})
covered = {str(r.get('match_id')) for r in rows if r.get('odds') is not None}
now = time.time()
expected = {str(m.get('match_id')) for m in matches
            if isinstance(m.get('start_ts'), (int, float))
            and now + 30 * 60 < m['start_ts'] <= now + 6 * 3600}
print('TOTAL_MATCHES', len(matches), flush=True)
print('MATCHES_WITH_PRICED_MARKETS', len(covered), flush=True)
print('MATCHES_EXPECTED_TO_HAVE_MARKETS_WITHIN_6H', len(expected), flush=True)
if not expected or not expected.issubset(covered):
    raise SystemExit('Couverture insuffisante à moins de 6 h du match: %d/%d matchs tarifés' % (len(expected & covered), len(expected)))
print('TOTAL_PRICED_OUTCOMES', len(rows), flush=True)
print('UNIQUE_MARKETS', len(markets), flush=True)
for needle in ('points du joueur : 1 ou plus', 'points du joueur : 2 ou plus', 'passes décisives du joueur : 1 ou plus', 'passes décisives du joueur : 2 ou plus', 'Buteur'):
    found = [r for r in rows if str(r.get('market') or '').lower() == needle.lower()]
    print('CHECK', needle, 'rows=', len(found), 'priced=', sum(r.get('odds') is not None for r in found), flush=True)
    if needle.lower() in ('points du joueur : 1 ou plus', 'points du joueur : 2 ou plus', 'passes décisives du joueur : 1 ou plus', 'passes décisives du joueur : 2 ou plus') and not found:
        raise SystemExit('Marché joueur obligatoire absent: ' + needle)
if len(markets) < 10:
    raise SystemExit('Catalogue trop incomplet: seulement %d marchés distincts' % len(markets))
if not rows or not any(r.get('odds') is not None for r in rows):
    raise SystemExit('Aucune cote réelle récupérée')
print('FULL_REFRESH_VALIDATED', datetime.now(timezone.utc).isoformat(), flush=True)
