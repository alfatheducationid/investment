import unittest
from unittest.mock import patch
from datetime import date
from engine import market_health
class MarketRepairDrain(unittest.TestCase):
    def test_multiple_batches_same_run(self):
        data=[dict(processed=1000,pending=2001,freshness={}),dict(processed=1000,pending=1001,freshness={}),dict(processed=1000,pending=1,freshness={}),dict(processed=1,pending=0,freshness={})]
        with patch("engine.market_health.run_batch",side_effect=data) as run:
            result=market_health.run(None,{},date(2026,12,10))
        self.assertEqual(result["processed"],3001)
        self.assertEqual(result["pending"],0)
        self.assertEqual(run.call_count,4)
    def test_no_progress_or_cooldown(self):
        for d in (dict(processed=0,pending=20,freshness={}),dict(processed=4,pending=20,freshness={},paused=True)):
            with patch("engine.market_health.run_batch",return_value=d) as run:
                result=market_health.run(None,{},date(2026,12,10))
            self.assertEqual(result["pending"],20)
            self.assertEqual(run.call_count,1)
