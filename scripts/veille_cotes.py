#!/usr/bin/env python3
"""Surveille Winamax : collecte toutes les 10 min et publie dès qu'un match reçoit ses cotes.

GitHub ne lance les tâches planifiées que toutes les quelques heures : un seul
lancement reste donc actif et boucle. La boucle s'arrête quand la soirée est
complète (cotes figées jusqu'au lendemain) ou avant la limite de durée du job.
"""
import json, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT/"scripts"))
from refresh import journee

ODDS=ROOT/"data/winamax_nhl_odds.json"
PAUSE=600
DUREE=5*3600+20*60

def lire():
    try: return json.loads(ODDS.read_text(encoding="utf-8"))
    except Exception: return {}

def cotes_presentes(p):
    """Les couples (match, marché) déjà tarifés."""
    return {(str(r.get("match_id")),r.get("target")) for r in p.get("outcomes") or []}

def sh(*cmd,check=True):
    return subprocess.run(cmd,cwd=ROOT,check=check).returncode

def passage():
    """Une collecte ; retourne True quand il n'y a plus rien à faire ce soir."""
    sh("git","pull","--quiet","--rebase","origin","main")
    avant=lire()
    if avant.get("journee_complete")==journee(datetime.now(timezone.utc).timestamp()):
        print("Cotes déjà complètes pour la soirée.")
        return True
    sh(sys.executable,"scripts/refresh.py")
    apres=lire()
    if not apres.get("outcomes"):
        raise RuntimeError("aucune cote tarifée")
    complet=bool(apres.get("journee_complete"))
    nouvelles=cotes_presentes(apres)-cotes_presentes(avant)
    sh("git","add","-f",str(ODDS))
    if sh("git","diff","--cached","--quiet",check=False):
        sh("git","commit","--quiet","-m","odds: refresh Winamax player markets")
        sh("git","pull","--quiet","--rebase","origin","main")
        sh("git","push","--quiet","origin","HEAD:main")
        if nouvelles or complet:
            print(f"{len(nouvelles)} nouveaux marchés : publication du site.")
            if sh("gh","workflow","run","refresh.yml","--ref","main","-f","deploy=true",check=False):
                print("::warning::publication à relancer à la main")
    return complet

def main():
    fin=time.monotonic()+DUREE
    reussites=echecs=0
    while True:
        try:
            if passage(): return 0
            reussites+=1
        except Exception as exc:
            echecs+=1
            print(f"::warning::collecte échouée, nouvel essai dans 10 min : {exc}",flush=True)
            sh("git","rebase","--abort",check=False)
        if time.monotonic()+PAUSE>fin: break
        time.sleep(PAUSE)
    return 1 if echecs and not reussites else 0

if __name__=="__main__":
    raise SystemExit(main())
