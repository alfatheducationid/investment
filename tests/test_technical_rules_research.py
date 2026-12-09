import unittest
from engine.technical_rules_research import evaluate_scores,RSI,RVOL,ATR_PERCENTILE
from engine.analytics import technical,curve
from engine.smoke import bars
class TechnicalRules(unittest.TestCase):
    def test_curve_peaks(self):
        self.assertEqual(curve(60,RSI),100)
        self.assertEqual(curve(1.5,RVOL),100)
        self.assertEqual(curve(45,ATR_PERCENTILE),100)
        self.assertLess(curve(90,RSI),curve(60,RSI))
        self.assertLess(curve(5,RVOL),curve(1.5,RVOL))
        self.assertLess(curve(95,ATR_PERCENTILE),curve(45,ATR_PERCENTILE))
    def test_peer_and_full_weight(self):
        items=[dict(stock_id=str(i),sic="3571",metrics=technical(bars(i))) for i in range(12)]
        result=evaluate_scores(items)
        self.assertEqual(len(result),12)
        self.assertTrue(all(len(x["components"])==7 and 0<=x["candidate"]<=100 for x in result.values()))
        self.assertEqual(evaluate_scores(items[:9]),{})
    def test_adjusted_atr_split(self):
        rows=bars(1)
        original=technical(rows)["atr14_pct"]
        for r in rows[:-3]:
            for k in ("open","high","low","close"):r[k]*=2
        self.assertAlmostEqual(technical(rows)["atr14_pct"],original)
