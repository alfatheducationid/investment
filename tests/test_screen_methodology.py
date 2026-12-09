import unittest,tempfile
from engine.analytics import fundamentals,fact_series,screen
from engine.pipeline import State
from engine.smoke import seed,bars,facts,DAY
class ScreenMethodology(unittest.TestCase):
    def test_missing_prior_fiscal_year(self):
        rows=facts(1)
        for x in rows:
            if x["end"]=="2024-12-31":
                x["end"]="2023-12-31"
                if x["start"]:x["start"]="2023-01-01"
        f=fundamentals(rows)
        self.assertIsNone(f["revenue_growth"])
        self.assertIsNone(f["net_income_growth"])
        self.assertIsNone(f["roe"])
    def test_conflicting_latest_fact(self):
        rows=facts(1)
        x=next(x for x in rows if x["tag"]=="Revenues" and x["end"]=="2025-12-31")
        rows.append(dict(x,value=x["value"]+100))
        self.assertNotIn("2025-12-31",fact_series(rows,["Revenues"]))
    def test_loss_and_negative_equity(self):
        rows=facts(1)
        for x in rows:
            if x["end"]=="2025-12-31" and x["tag"] in ("NetIncomeLoss","StockholdersEquity"):x["value"]=-10
        f=fundamentals(rows)
        self.assertLess(f["net_income_growth"],-1)
        self.assertEqual(f["earnings_context"],"LOSS")
        self.assertIsNone(f["roe"])
        self.assertIsNone(f["debt_equity"])
    def test_unapproved_curves_not_complete(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);stocks=seed(s)
            for r in stocks:
                i=int(r["id"]);s.put("market/"+r["id"],bars(i));s.put("financial/"+r["id"],facts(i))
            for k in ("collect-market","collect-financial"):s.put("jobs/"+k,{"initial_complete":True})
            result=screen(s,DAY)
            self.assertEqual(result["ranked"],0)
            self.assertFalse(result["initial_complete"])
            self.assertTrue(s.get("jobs/screen")["assessment_complete"])
            self.assertEqual(len(result["missing_technical_rules"]),3)
