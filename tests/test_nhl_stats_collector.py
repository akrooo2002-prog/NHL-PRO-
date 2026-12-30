import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import unittest
from datetime import datetime, timezone
from nhl_stats_collector import current_season_id, REPORT_CATALOG, aggregate_boxscore

class OfficialNHLCollectorTests(unittest.TestCase):
    def test_season_id(self):
        self.assertEqual(current_season_id(datetime(2026,12,30,tzinfo=timezone.utc)),20262027)
        self.assertEqual(current_season_id(datetime(2027,3,15,tzinfo=timezone.utc)),20262027)
        self.assertEqual(current_season_id(datetime(2027,9,1,tzinfo=timezone.utc)),20272028)

    def test_report_catalog_size(self):
        self.assertEqual(sum(map(len,REPORT_CATALOG.values())),50)

    def test_shootout_counts_only_winning_goal_in_official_score(self):
        plays=[]
        for owner in (18,14):
            for i in range(4):
                plays.append({"typeDescKey":"goal","periodDescriptor":{"periodType":"REG"},
                              "details":{"eventOwnerTeamId":owner,"scoringPlayerId":1000+owner+i}})
        for _ in range(32):
            plays.append({"typeDescKey":"shot-on-goal","periodDescriptor":{"periodType":"REG"},
                          "details":{"eventOwnerTeamId":18}})
        for _ in range(25):
            plays.append({"typeDescKey":"shot-on-goal","periodDescriptor":{"periodType":"REG"},
                          "details":{"eventOwnerTeamId":14}})
        for owner in (14,18):
            plays.append({"typeDescKey":"goal","periodDescriptor":{"periodType":"SO"},
                          "details":{"eventOwnerTeamId":owner,"scoringPlayerId":2000+owner}})
        pbp={"id":2026020628,"awayTeam":{"id":18,"abbrev":"NSH","score":5,"sog":36},
             "homeTeam":{"id":14,"abbrev":"TBL","score":4,"sog":29},"plays":plays}
        result=aggregate_boxscore(pbp)
        self.assertEqual(result["validation"],{"goals_match":True,"sog_match":True})
        self.assertEqual(result["away"]["goals_agreges"],5)
        self.assertEqual(result["home"]["goals_agreges"],4)

    def test_play_by_play_aggregation(self):
        pbp={
          "id":123,"awayTeam":{"id":1,"abbrev":"AAA","score":1,"sog":2},
          "homeTeam":{"id":2,"abbrev":"BBB","score":0,"sog":1},
          "rosterSpots":[{"playerId":10,"firstName":{"default":"Test"},"lastName":{"default":"Scorer"}}],
          "plays":[
            {"typeDescKey":"goal","details":{"eventOwnerTeamId":1,"scoringPlayerId":10,"goalieInNetId":20}},
            {"typeDescKey":"shot-on-goal","details":{"eventOwnerTeamId":1,"shootingPlayerId":10,"goalieInNetId":20}},
            {"typeDescKey":"shot-on-goal","details":{"eventOwnerTeamId":2,"shootingPlayerId":30,"goalieInNetId":40}},
          ]}
        result=aggregate_boxscore(pbp)
        self.assertEqual(result["validation"],{"goals_match":True,"sog_match":True})
        scorer=next(x for x in result["players"] if x["player_id"]==10)
        self.assertEqual((scorer["goals"],scorer["points"],scorer["shots"]),(1,1,2))

if __name__=="__main__": unittest.main()
