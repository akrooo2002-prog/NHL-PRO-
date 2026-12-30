#!/usr/bin/env python3
"""Tests unitaires hors-ligne du parseur Winamax (aucun accès réseau)."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from winamax_collector import parse, decode, TARGETS

def test_six_markets():
    bets={}; outcomes={}; odds={}; oid=100
    for market,base in ((9267,6366),(969,3174)):
        for n in (1,2,3):
            betid=str(500+n+market)
            bets[betid]={"marketId":market,"betType":base,"betId":betid,
              "specialBetValue":f"total={n}","betTypeName":f"marché {n}",
              "outcomes":[oid]}
            outcomes[str(oid)]={"label":f"Joueur {n}","playerId":n,"srPlayerId":f"sr:player:{n}",
              "competitorId":1,"team":1,"available":True}
            odds[str(oid)]=2.15+n/10
            oid+=1
    # Buteur (968) doit être ignoré, jamais converti en passeur/pointeur.
    bets["999"]={"marketId":968,"betId":"999","specialBetValue":"total=1","outcomes":[999]}
    outcomes["999"]={"label":"Joueur Buteur","playerId":99}; odds["999"]=3.1
    rows=parse({"bets":bets,"outcomes":outcomes,"odds":odds,"competitors":{"1":{"name":"Équipe"}}},
               {"match_id":"123"})
    counts={t:sum(r["target"]==t for r in rows) for t in TARGETS}
    assert counts=={t:1 for t in TARGETS},counts
    assert len(rows)==6 and all(r["selection"]==r["player"] for r in rows)
    assert all(r["team_name"]=="Équipe" for r in rows)
    print("[OK] six marchés séparés, cotes réelles, sélection et équipe")

def test_no_price_no_fake():
    raw={"bets":{"1":{"marketId":9267,"specialBetValue":"total=1","outcomes":[7]},
                 "2":{"marketId":968,"specialBetValue":"total=1","outcomes":[8]}},
         "outcomes":{"7":{"label":"Sans cote"},"8":{"label":"Buteur"}},
         "odds":{}}
    assert parse(raw,{"match_id":"123"})==[]
    print("[OK] sans cote exclue et Buteur jamais substitué")

def test_decode():
    assert decode('42["m", {"requestId":"x","bets":{}}]')["requestId"]=="x"
    assert decode("2probe") is None
    print("[OK] décodage WebSocket")

if __name__=="__main__":
    test_six_markets(); test_no_price_no_fake(); test_decode()
    print("[TOUS LES TESTS OFFLINE PASSENT]")
