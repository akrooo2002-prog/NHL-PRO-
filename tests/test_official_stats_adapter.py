import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import unittest
from unittest.mock import patch
import fetch_pronos
import nhl_stats_collector

class FakeNHLClient:
    def stats_all(self, endpoint, season, game_type=2, sorts=None, limit=100):
        if endpoint == "skater/summary":
            return ([{"playerId":101,"skaterFullName":"Test Skater","teamAbbrevs":"AAA","positionCode":"C","gamesPlayed":20,"goals":10,"assists":20,"points":30,"shots":100,"ppGoals":3,"ppPoints":8,"evGoals":7,"timeOnIcePerGame":900}],1,None)
        if endpoint == "skater/realtime":
            return ([{"playerId":101,"hits":40,"blockedShots":12,"giveaways":5,"takeaways":7}],1,None)
        if endpoint == "goalie/summary":
            return ([{"playerId":201,"goalieFullName":"Test Goalie","teamAbbrevs":"AAA","gamesPlayed":10,"gamesStarted":10,"wins":6,"losses":3,"otLosses":1,"goalsAgainst":20,"shotsAgainst":220,"saves":200,"shutouts":1,"goalsAgainstAverage":2.0,"timeOnIce":36000}],1,None)
        if endpoint == "team/summary":
            return ([{"teamFullName":"Test Team","gamesPlayed":20,"goalsForPerGame":3.0,"shotsForPerGame":30.0,"goalsAgainstPerGame":2.0,"shotsAgainstPerGame":28.0,"powerPlayPct":0.22,"penaltyKillPct":0.81}],1,None)
        raise AssertionError(endpoint)

class OfficialStatsAdapterTests(unittest.TestCase):
    def test_model_history_covers_last_ten_seasons(self):
        self.assertEqual(len(fetch_pronos.SEASONS),10)
        self.assertEqual(fetch_pronos.SEASONS[0],"20172018")
        self.assertEqual(fetch_pronos.SEASONS[-1],"20262027")

    def test_stats_rest_fields_are_adapted_without_loss(self):
        fetch_pronos._CLUB_STATS_CACHE.clear()
        with patch.object(nhl_stats_collector,"NHLClient",FakeNHLClient):
            skaters,goalies,teams=fetch_pronos._club_stats_for_season("20262027")
        p=next(x for x in skaters if x["playerId"]==101)
        self.assertEqual((p["ppGoals"],p["ppPoints"],p["evGoals"]),(3,8,7))
        self.assertEqual((p["hits"],p["blockedShots"],p["giveaways"],p["takeaways"]),(40,12,5,7))
        self.assertEqual(p["timeOnIcePerGame"],900)
        g=next(x for x in goalies if x["playerId"]==201)
        self.assertAlmostEqual(g["savePct"],200/220)
        self.assertEqual(teams[0]["powerPlayPct"],0.22)
        self.assertEqual(teams[0]["penaltyKillPct"],0.81)

if __name__=="__main__": unittest.main()
