from __future__ import annotations
import time
from winamax_nhl import list_nhl_matches, fetch_match_markets

def main():
    matches = list_nhl_matches()
    print('MATCHES', len(matches), flush=True)
    if not matches:
        raise SystemExit('Aucun match NHL retourné par tournament:142')
    now = time.time()
    upcoming = [m for m in matches if isinstance(m.get('start_ts'), (int, float)) and m['start_ts'] > now]
    candidates = upcoming or matches
    tested = []
    success = False
    for match in candidates[:3]:
        mid = str(match['match_id'])
        print('TEST_MATCH', mid, match.get('title'), flush=True)
        rows = fetch_match_markets(mid)
        names = {str(r.get('market') or '').lower() for r in rows}
        points = [n for n in names if 'points du joueur' in n]
        assists = [n for n in names if 'passes décisives du joueur' in n]
        scorers = [n for n in names if n == 'buteur']
        print('ROWS', len(rows), 'UNIQUE_MARKETS', len(names), flush=True)
        print('POINTS_MARKETS', sorted(points), flush=True)
        print('ASSISTS_MARKETS', sorted(assists), flush=True)
        print('SCORER_MARKETS', sorted(scorers), flush=True)
        print('ALL_MARKETS', sorted(names), flush=True)
        tested.append((mid, len(rows), len(points), len(assists), len(scorers)))
        if len(points) >= 3 and len(assists) >= 3 and scorers:
            success = True
            break
    print('SUMMARY', tested, flush=True)
    if not success:
        raise SystemExit('Route match:<id> répond, mais aucune grille prématch complète (points 1+/2+/3+, passes 1+/2+/3+, buteur) confirmée sur les matchs testés.')
    print('SUCCESS: grille complète de marchés joueurs et buteurs récupérée.', flush=True)

if __name__ == '__main__':
    main()
