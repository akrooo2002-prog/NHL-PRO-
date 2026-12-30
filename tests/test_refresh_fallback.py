import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scripts.refresh as refresh

class WinamaxGlobalFailureFallbackTests(unittest.TestCase):
    def test_http_403_preserves_previous_snapshot_and_returns_success(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/"winamax_nhl_odds.json"
            original={"updated_at":"2026-12-30T10:00:00+00:00","source":"Winamax",
                      "matches":[{"match_id":"123","outcomes":[{"match_id":"123","target":"1 point ou plus","odds":1.5}]}],
                      "outcomes":[{"match_id":"123","target":"1 point ou plus","odds":1.5}],
                      "summary":{"1 point ou plus":1}}
            out.write_text(json.dumps(original),encoding="utf-8")
            class Forbidden:
                def __init__(self): raise RuntimeError("Winamax HTTP 403")
            raw=Path(td)/"raw"
            with patch.object(refresh,"OUT",out), patch.object(refresh,"RAW",raw), patch.object(refresh,"Collector",Forbidden):
                self.assertEqual(refresh.main(),0)
            saved=json.loads(out.read_text(encoding="utf-8"))
            diagnostic=json.loads((raw/"global_error.json").read_text(encoding="utf-8"))
            self.assertEqual(diagnostic["preserved_outcomes"],1)
            self.assertIn("HTTP 403",diagnostic["error"])
            self.assertEqual(saved["outcomes"],original["outcomes"])
            self.assertEqual(saved["updated_at"],original["updated_at"])
            self.assertEqual(saved["collection_status"],"stale")
            self.assertIn("HTTP 403",saved["collection_error"])
            self.assertIn("last_attempt_at",saved)

    def test_without_previous_snapshot_global_403_still_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/"winamax_nhl_odds.json"
            class Forbidden:
                def __init__(self): raise RuntimeError("Winamax HTTP 403")
            with patch.object(refresh,"OUT",out), patch.object(refresh,"RAW",Path(td)/"raw"), patch.object(refresh,"Collector",Forbidden):
                with self.assertRaisesRegex(RuntimeError,"aucun snapshot antérieur"):
                    refresh.main()
            self.assertFalse(out.exists())

if __name__=="__main__":
    unittest.main()
