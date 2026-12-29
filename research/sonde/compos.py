"""Sur les vraies données : quels joueurs du site seraient déclarés « hors compo » ?"""
import json, re, unicodedata, urllib.request

BASE = "https://refonte-apple-sports-pages.nhl-pro-site.pages.dev/"


def lire(chemin):
    req = urllib.request.Request(BASE + chemin, headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(req, timeout=60))


def simple(s):
    s = unicodedata.normalize("NFD", s)
    return " ".join(re.sub(r"[^a-zA-Z ]", "", s).lower().split())


index = lire("data/index.json")
date = sorted(g["date"] for g in index["games"] if g["date"] >= "2026-12-29")[0]
infos = {g["id"]: g for g in index["games"]}
for j_ in lire(f"data/jour-{date}.json")["games"]:
    g = {**infos[j_["id"]], **j_}
    compos = lire(f"api/compos?eq={g['home']},{g['away']}")["equipes"]
    for ab, c in compos.items():
        noms = {simple(j["n"]): j for j in c["joueurs"] if not j.get("out")}
        sortis = []
        for p in g["players"]:
            if p["abbr"] != ab:
                continue
            n = simple(p["name"])
            proches = [m for m in noms if m[0] == n[0] and m.split(" ", 1)[1:] == n.split(" ", 1)[1:]]
            if n not in noms and len(proches) != 1:
                sortis.append(f"{p['name']} ({p['pointeur']['prob']:.0%})")
        dans = sum(1 for j in c["joueurs"] if j.get("l"))
        print(date, ab, "maj", c["maj"], "patineurs", dans, "| hors compo :", ", ".join(sortis) or "aucun")
        print("   noms de la compo :", ", ".join(j["n"] for j in c["joueurs"]))
