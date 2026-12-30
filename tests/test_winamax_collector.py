#!/usr/bin/env python3
"""Tests unitaires hors-ligne du parseur Winamax (aucun accès réseau)."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from winamax_collector import parse, decode, TARGETS, merge_six_markets, classify_market_status
from winamax_nhl import _rows_from_catalog, dedupe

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


def test_existing_markets_are_preserved():
    bets={}; outcomes={}; odds={}; oid=10
    for market,base,phrase in ((9267,6366,"Passes décisives du joueur"),(969,3174,"Points du joueur")):
        for n in (1,2,3):
            bets[str(oid)]={"matchId":"123","marketId":market,"betType":base,"betId":oid,
                "betTypeName":f"{phrase} : {n} ou plus","specialBetValue":f"total={n}",
                "betTypeCategory":"Stats joueurs","outcomes":[oid]}
            outcomes[str(oid)]={"label":f"Joueur {oid}","playerId":oid,"available":True}
            odds[str(oid)]=2.2
            oid+=1
    bets["99"]={"matchId":"123","marketId":968,"betTypeName":"Buteur","betId":99,
        "betTypeCategory":"Buteurs","outcomes":[99]}
    outcomes["99"]={"label":"Buteur conservé","playerId":99,"available":True}; odds["99"]=3.4
    raw={"matches":{"123":{"matchId":"123","title":"Match test"}},"bets":bets,
         "outcomes":outcomes,"odds":odds}
    # Les identifiants peuvent arriver en chaînes dans une réponse future.
    for bet in bets.values():
        bet["marketId"]=str(bet["marketId"]); bet["betId"]=str(bet["betId"])
    six=parse(raw,{"match_id":"123"})
    rows=merge_six_markets(dedupe(_rows_from_catalog("123",raw)),six)
    assert len(rows)==7,[(r.get("target"),r.get("player")) for r in rows]
    assert sum(r["target"]=="Buteur" for r in rows)==1
    assert all(sum(r["target"]==t for r in rows)==1 for t in TARGETS)
    print("[OK] les six marchés réparés coexistent avec Buteur")



def test_duo_trio_and_one_plus_markets_are_preserved():
    bets={}; outcomes={}; odds={}; oid=200
    samples=[
        ("Buteur", "Buteurs", 968, "Cole Caufield"),
        ("Duo Buteurs - Cole Caufield + Nick Suzuki", "Buteurs", 970, "Plus de 1,5"),
        ("Trio Buteurs - Cole Caufield + Nick Suzuki + Matthew Knies", "Buteurs", 971, "Plus de 2,5"),
        ("Double chance buteur", "Buteurs", 972, "Nick Suzuki ou Cole Caufield"),
        ("Triple chance buteur", "Buteurs", 973, "Nick Suzuki ou Cole Caufield ou Matthew Knies"),
        ("Chaque joueur marque", "Buteurs", 974, "Cole Caufield et Nick Suzuki"),
        ("Buteur et son équipe gagne", "Buteurs", 975, "Cole Caufield"),
        ("1er tiers-temps - Buteur", "Buteurs", 976, "Cole Caufield"),
    ]
    for title,category,market,label in samples:
        bets[str(oid)]={"matchId":"123","marketId":market,"betTypeName":title,
            "betTypeCategory":category,"betId":oid,"outcomes":[oid]}
        outcomes[str(oid)]={"label":label,"playerId":oid,"available":True}
        odds[str(oid)]=3.25
        oid+=1
    raw={"matches":{"123":{"matchId":"123","title":"Match test"}},"bets":bets,
         "outcomes":outcomes,"odds":odds}
    history=_rows_from_catalog("123",raw)
    six=parse(raw,{"match_id":"123"})
    merged=merge_six_markets(dedupe(history),six)
    targets={r["target"] for r in merged}
    assert "Duo buteurs" in targets,targets
    assert "Trio buteurs" in targets,targets
    assert "Double chance buteur" in targets,targets
    assert "Triple chance buteur" in targets,targets
    assert "Chaque joueur marque" in targets,targets
    assert "Buteur et son equipe gagne" in targets,targets
    assert "1er tiers-temps - Buteur" in targets,targets
    assert sum(r["target"]=="Buteur" for r in merged)==1
    print("[OK] Duo/Trio et marchés historiques conservés par la fusion")


def test_premarket_catalog_near_24h_is_not_partial_failure():
    now=1000000
    empty={t:0 for t in TARGETS}
    # A 42-bet catalogue means the player props have not been published yet,
    # even when the match is only minutes inside the old 24h cutoff.
    status,missing=classify_market_status(empty,42,now+23.96*3600,now)
    assert status=="props_not_published_yet",(status,missing)
    # A full player-market catalogue with missing thresholds is a real partial.
    status,missing=classify_market_status(empty,106,now+23.96*3600,now)
    assert status.startswith("partial_missing:"),(status,missing)
    # Once the match has started, removed props are not a pre-publication state.
    status,missing=classify_market_status(empty,62,now-1,now)
    assert status=="live_props_removed",(status,missing)
    # Complete six-market coverage is always available.
    complete={t:36 for t in TARGETS}
    assert classify_market_status(complete,106,now+3600,now)[0]=="available"
    print("[OK] pré-publication 42 bets correctement classée même juste sous 24h")

if __name__=="__main__":
    test_six_markets(); test_no_price_no_fake(); test_decode(); test_existing_markets_are_preserved(); test_duo_trio_and_one_plus_markets_are_preserved(); test_premarket_catalog_near_24h_is_not_partial_failure()
    print("[TOUS LES TESTS OFFLINE PASSENT]")
