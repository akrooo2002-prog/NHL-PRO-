"""Regarde la structure publique d'une page de compositions Daily Faceoff."""
import json
import re
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36", "Accept": "text/html"}
for slug in ("calgary-flames", "montreal-canadiens", "st-louis-blues", "utah-mammoth"):
    url = f"https://www.dailyfaceoff.com/teams/{slug}/line-combinations"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
            html = r.read().decode("utf-8", "replace")
    except Exception as e:
        print(slug, "ERREUR", e)
        continue
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.S)
    print(slug, len(html), "données" if m else "pas de données")
    if not m or slug != "calgary-flames":
        continue
    d = json.loads(m.group(1))["props"]["pageProps"]
    print("pageProps", list(d))
    c = d.get("combinations") or {}
    print("combinations", {k: (v if not isinstance(v, (list, dict)) else type(v).__name__) for k, v in c.items()})
    joueurs = c.get("players") or []
    print("nb", len(joueurs))
    if joueurs:
        print("champs", list(joueurs[0]))
    vus = set()
    for p in joueurs:
        cle = (p.get("categoryIdentifier"), p.get("groupIdentifier"), p.get("positionIdentifier"))
        vus.add(cle)
        if p.get("injuryStatus") or p.get("gameTimeDecision"):
            print("blessé", p.get("name"), cle, p.get("injuryStatus"), p.get("gameTimeDecision"))
    for v in sorted(vus, key=str):
        print(v)
