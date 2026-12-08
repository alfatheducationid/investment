import unittest
from datetime import date,timedelta
from engine.technical_challenger import WEIGHTS,BASE_WEIGHTS,features,score_cohort
from engine.technical_backtest import evaluate
def bars(i,n=400):
    return [dict(price_date=(date(2024,1,1)+timedelta(days=j)).isoformat(),open=100+i+j*.1,high=102+i+j*.1,low=98+i+j*.1,close=100+i+j*.1,adjusted_close=100+i+j*.1,volume=1000+j) for j in range(n)]
class Challenger(unittest.TestCase):
    def test_weights_alignment(self):
        self.assertEqual(sum(WEIGHTS.values()),100)
        self.assertEqual(sum(BASE_WEIGHTS.values()),100)
        f=features(bars(1));self.assertEqual(f["ma_alignment"],100)
        self.assertGreater(f["sma200_slope"],0)
    def test_no_future(self):
        r=bars(1);f=features(r[:300]);r[350]["adjusted_close"]=100000
        self.assertEqual(features(r[:300]),f)
    def test_peer_gate(self):
        items=[dict(stock_id=str(i),sic="3571",sector="tech",features=features(bars(i))) for i in range(12)]
        self.assertIsNotNone(score_cohort(items)["0"]["challenger"]["score"])
        self.assertIsNone(score_cohort(items[:2])["0"]["challenger"]["score"])
    def test_backtest(self):
        d={str(i):dict(rows=bars(i),dates=[x["price_date"] for x in bars(i)],sic="3571",sector="tech") for i in range(12)}
        self.assertGreater(evaluate(d)["signal_months"],0)
