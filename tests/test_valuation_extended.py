import unittest
from unittest.mock import patch
from engine.valuation_extended import build_extended,returns,bridge
from engine.analytics import value_model
from test_auto_valuation import AutoValuation,DAY
class Extended(unittest.TestCase):
    def setUp(self):
        self.fixture=AutoValuation();self.fixture.setUp()
    @patch("engine.auto_valuation.rates",return_value=(.1,1.,48))
    @patch("engine.valuation_extended.rates",return_value=(.1,1.,48))
    def test_residual_fallback(self,*_):
        f=self.fixture
        rows=[r for r in f.rows if r["tag"]!="ShortTermBorrowings"]
        m=build_extended(f.stock,"general",rows,f.market,[],DAY)
        self.assertEqual(m["method"],"residual_income")
        self.assertTrue(m["fallback_reasons"])
        self.assertGreater(value_model(m)["base"],0)
    @patch("engine.valuation_extended.rates",return_value=(.1,1.,48))
    def test_brokerage_fallback(self,_):
        f=self.fixture
        m=build_extended(f.stock,"brokerage",f.rows,f.market,[],DAY)
        self.assertEqual(m["method"],"residual_income")
    def test_probability_not_invented(self):
        self.assertIsNone(returns({},10,"2026-12-08","2026-12-08")["expected_return"])
        q={"return_assumptions":{"verified":True,"sources":["fixture"],"probability_basis":"fixture only","probabilities":{"bear":.2,"base":.5,"bull":.3},"exit_prices":{"bear":8,"base":12,"bull":16},"cash_distributions":{"bear":0,"base":0,"bull":0},"horizon_years":2}}
        self.assertAlmostEqual(returns(q,10,"2026-12-08","2026-12-08")["expected_return"],.24)
        self.assertIsNone(returns(q,10,"2026-12-09","2026-12-08")["expected_return"])
    def test_scenario_range_without_probabilities(self):
        q={"return_assumptions":{"verified":True,"sources":["fixture"],"exit_prices":{"bear":8,"base":12,"bull":16},"cash_distributions":{"bear":1,"base":1,"bull":1},"horizon_years":2}}
        r=returns(q,10,"2026-12-08","2026-12-08")
        self.assertEqual(r["return_status"],"PROVISIONAL_SCENARIO_RANGE")
        self.assertIsNone(r["scenario_probabilities"])
        self.assertIsNone(r["expected_return"])
        self.assertAlmostEqual(r["scenario_annualized_returns"]["base"],1.3**.5-1)
        self.assertAlmostEqual(r["annualized_return_range"][0],.9**.5-1)
        self.assertIsNone(returns(q,10,"2026-12-09","2026-12-08")["expected_return"])
        self.assertNotIn("scenario_returns",returns(q,10,"2026-12-09","2026-12-08"))
    def test_share_guard(self):
        with self.assertRaisesRegex(ValueError,"share/ADS"):
            bridge(dict(self.fixture.stock,id="ADR"),[],DAY,2,{})
