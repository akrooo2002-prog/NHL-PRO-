import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from winamax_nhl import refresh_odds

p = refresh_odds(progress=True)
outcomes = p.get("outcomes") or []
matches = p.get("matches") or []
print(len(outcomes), "cotes,",
      len(matches), "matchs", flush=True)

# Ne jamais publier un fichier vide : cela effacerait les dernières cotes
# valides et donnerait l'impression que le scraper fonctionne.
if not outcomes:
    raise SystemExit(
        "ERREUR: aucune cote joueur exploitable. "
        "Le fichier existant est conserve; verifier la capture Winamax."
    )

out = pathlib.Path("data/winamax_nhl_odds.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
print("OK: fichier Winamax ecrit avec", len(outcomes), "cotes.", flush=True)
