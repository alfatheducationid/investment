import unittest
from engine.scoring import weighted, score_row, rank, TECH
from engine.valuation import dcf, margin_of_safety

class TestEngine(unittest.TestCase):
    def test_shrink(self):
        a=weighted(dict(a=80,b=80,c=80),dict(a=25,b=25,c=25,d=25))
        self.assertEqual(a["score"],72.5)
        self.assertEqual(a["confidence"],.75)
    def test_missing(self):
        self.assertIsNone(weighted(dict(a=90),dict(a=50,b=50))["score"])
    def test_composite(self):
        a=score_row(dict(stock_id=1,status="scored_provisional",fundamental_metrics=dict(scoring_v4=dict(weights=dict(a=40,b=30,c=30)),component_scores=dict(a=80,b=80,c=80)),technical_metrics=dict(component_scores=dict.fromkeys(TECH,60))))
        self.assertAlmostEqual(a["core"],76)
        self.assertAlmostEqual(a["tactical"],66)
        self.assertEqual(rank([a])[0]["core_rank"],1)
    def test_unresolved(self):
        self.assertIsNone(score_row(dict(stock_id=1,status="insufficient_fundamental"))["core"])
    def test_dcf(self):
        self.assertAlmostEqual(dcf([10]*5,.1,0,10,kind="FCFE"),10)
        self.assertAlmostEqual(dcf([10]*5,.1,0,10,kind="FCFF",net_debt=20),8)
        self.assertAlmostEqual(margin_of_safety(10,8),.2)
    def test_invalid(self):
        with self.assertRaises(ValueError):
            dcf([10]*5,.1,.1,10,kind="FCFE")
        with self.assertRaises(ValueError):
            dcf([10]*5,.1,0,10,kind="FCFF")
