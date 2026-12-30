import json
import unittest
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs
import nhl_stats_collector as nhl


class FakeResponse:
    def __init__(self, payload): self.payload=payload
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def read(self): return json.dumps(self.payload).encode()


class CollectorTests(unittest.TestCase):
    def test_catalog_has_exactly_50_official_reports(self):
        self.assertEqual(sum(map(len, nhl.REPORT_CATALOG.values())),50)
        self.assertEqual((len(nhl.REPORT_CATALOG["skater"]),len(nhl.REPORT_CATALOG["goalie"]),len(nhl.REPORT_CATALOG["team"])),(18,8,24))

    def test_stats_request_uses_canonical_compact_parameters(self):
        c=nhl.NHLClient(delay_s=0)
        seen={}
        def fake(url,timeout):
            seen["url"]=url
            return FakeResponse({"data":[],"total":0})
        with patch("urllib.request.urlopen",fake):
            c.stats_rest_page("skater/summary",20262027)
        q=parse_qs(urlparse(seen["url"]).query)
        self.assertEqual(q["cayenneExp"],["gameTypeId=2 and seasonId<=20262027 and seasonId>=20262027"])
        self.assertEqual(q["isAggregate"],["false"])
        self.assertEqual(q["isGame"],["false"])
        self.assertEqual(json.loads(q["sort"][0]),[{"property":"playerId","direction":"ASC"}])
        self.assertNotIn(" ",q["sort"][0])

    def test_pagination_and_stable_total(self):
        c=nhl.NHLClient(delay_s=0); calls=[]
        def page(endpoint,season,game_type,sort,start,limit):
            calls.append(start)
            if start==0:return {"data":[{"playerId":1},{"playerId":2}],"total":3}
            return {"data":[{"playerId":3}],"total":3}
        c.stats_rest_page=page
        rows,total=c.stats_rest_all("skater/summary",20262027,page_size=2)
        self.assertEqual([x["playerId"] for x in rows],[1,2,3])
        self.assertEqual(total,3);self.assertEqual(calls,[0,2])

    def test_summary_realtime_join_and_app_map(self):
        c=nhl.NHLClient(delay_s=0)
        pages=[({"data":[{"playerId":10,"skaterFullName":"Test Player","gamesPlayed":10,"goals":5,"assists":7,"points":12,"shots":20,"timeOnIcePerGame":900}],"total":1}),
               ({"data":[{"playerId":10,"hits":30,"blockedShots":10,"giveaways":4,"takeaways":6}],"total":1})]
        c.stats_rest_all=lambda *a,**k: (pages.pop(0)["data"],pages[0]["total"] if False else 1)
        # use a deterministic fake for the two endpoints
        calls=[]
        def fake(endpoint,*args,**kwargs):
            calls.append(endpoint)
            if endpoint.endswith("summary"):return ([{"playerId":10,"skaterFullName":"Test Player","gamesPlayed":10,"goals":5,"assists":7,"points":12,"shots":20,"timeOnIcePerGame":900}],1)
            return ([{"playerId":10,"hits":30,"blockedShots":10}],1)
        c.stats_rest_all=fake
        rows,meta=c.skaters(20262027)
        app=nhl.to_app_map(rows)["10"]
        self.assertEqual(meta["merged"],1)
        self.assertEqual(app["perGame"],{"g":.5,"a":.7,"pts":1.2,"sh":2.0,"hits":3.0,"blocks":1.0})
        self.assertEqual(app["time_on_ice_per_game_sec"],900)

    def test_boxscore_regular_events_and_score_validation(self):
        pbp={"id":1,"awayTeam":{"id":1,"abbrev":"AAA","score":1,"sog":2},
             "homeTeam":{"id":2,"abbrev":"BBB","score":0,"sog":1},
             "rosterSpots":[],"plays":[
              {"typeDescKey":"goal","details":{"eventOwnerTeamId":1,"scoringPlayerId":11,"assist1PlayerId":12,"goalieInNetId":22}},
              {"typeDescKey":"shot-on-goal","details":{"eventOwnerTeamId":1,"shootingPlayerId":13,"goalieInNetId":22}},
              {"typeDescKey":"shot-on-goal","details":{"eventOwnerTeamId":2,"shootingPlayerId":21,"goalieInNetId":23}},
              {"typeDescKey":"hit","details":{"hittingPlayerId":11}},
              {"typeDescKey":"faceoff","details":{"winningPlayerId":12,"losingPlayerId":21}},
              {"typeDescKey":"penalty","details":{"committedByPlayerId":21,"drawnByPlayerId":11,"duration":120}}]}
        out=nhl.aggregate_boxscore(pbp)
        self.assertEqual(out["validation"],{"goals_match":True,"sog_match":True})
        by={p["player_id"]:p for p in out["players"]}
        self.assertEqual((by[11]["goals"],by[11]["points"],by[11]["hits"]),(1,1,1))
        self.assertEqual((by[12]["assists"],by[12]["faceoffWins"]),(1,1))
        self.assertEqual(by[21]["pim"],120)

    def test_shootout_is_separate_and_only_deciding_goal_counts_to_score(self):
        pbp={"id":2,"awayTeam":{"id":1,"abbrev":"AAA","score":2,"sog":1},
             "homeTeam":{"id":2,"abbrev":"BBB","score":1,"sog":1},
             "rosterSpots":[],"plays":[
              {"typeDescKey":"goal","periodDescriptor":{"periodType":"SO"},"details":{"eventOwnerTeamId":1,"scoringPlayerId":11}},
              {"typeDescKey":"shot-on-goal","periodDescriptor":{"periodType":"SO"},"details":{"eventOwnerTeamId":2,"shootingPlayerId":21,"goalieInNetId":11}}]}
        out=nhl.aggregate_boxscore(pbp)
        self.assertEqual(out["validation"],{"goals_match":True,"sog_match":True})
        by={p["player_id"]:p for p in out["players"]}
        self.assertEqual(by[11]["goals"],0)
        self.assertEqual(by[11]["shootoutGoals"],1)
        self.assertEqual(by[21]["shots"],0)

    def test_season_boundary(self):
        from datetime import datetime,timezone
        self.assertEqual(nhl.current_season_id(datetime(2026,12,30,tzinfo=timezone.utc)),20262027)
        self.assertEqual(nhl.current_season_id(datetime(2027,9,1,tzinfo=timezone.utc)),20272028)


if __name__=="__main__":
    unittest.main()
