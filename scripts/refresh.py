import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from winamax_nhl import refresh_odds

p = refresh_odds(progress=True)
out = pathlib.Path("data/winamax_nhl_odds.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
print(len(p["outcomes"]), "cotes,", len(p["matches"]), "matchs")
