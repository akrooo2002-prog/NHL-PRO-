import unittest
from datetime import datetime, timezone
from nhl_stats_collector import current_season_id, REPORT_CATALOG

class OfficialNHLCollectorTests(unittest.TestCase):
    def test_season_id(self):
        self.assertEqual(current_season_id(datetime(2026,12,30,tzinfo=timezone.utc)),20262027)
        self.assertEqual(current_season_id(datetime(2027,3,15,tzinfo=timezone.utc)),20262027)
        self.assertEqual(current_season_id(datetime(2027,9,1,tzinfo=timezone.utc)),20272028)

    def test_report_catalog_size(self):
        self.assertEqual(sum(map(len,REPORT_CATALOG.values())),50)

if __name__=="__main__": unittest.main()
