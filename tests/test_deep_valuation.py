import unittest
from datetime import date
from engine.valuation_quality import share_unit_guard
from engine.macro_inputs import parse_damodaran
from engine.deep_valuation import residual,model,assumption
from test_auto_valuation import AutoValuation,DAY
from unittest.mock import patch
class Deep(unittest.TestCase):
    def test_share_scale(self):
        f=AutoValuation();f.setUp()
        rows=[dict(x,value=0.0001) if x["unit"]=="shares" and x["end"]=="2025-12-31" else x for x in f.rows]
        with self.assertRaisesRegex(ValueError,"SHARE_UNIT_REVIEW"):share_unit_guard(rows)
        self.assertIn("NO_EXTREME",share_unit_guard(f.rows)["status"])
    def test_macro_date_and_basis(self):
        raw="Implied ERP on December 1, 2026 = 4.62% (Trailing 12 month, with adjusted payout); with the US treasury rate of 4.96% used as the riskfree rate"
        m=parse_damodaran(raw,DAY)
        self.assertAlmostEqual(m["risk_free"],.0496)
        self.assertAlmostEqual(m["equity_risk_premium"],.0462)
        with self.assertRaises(ValueError):parse_damodaran(raw,date(2027,3,1))
    def test_equity_projection(self):
        v,p=residual(100,[12]*5,[12]*5,.1,0,10)
        self.assertAlmostEqual(v,12)
        self.assertEqual(p[-1]["ending_equity"],100)
        self.assertAlmostEqual(p[-1]["roe"],.12)
    def test_evidence_required(self):
        with self.assertRaises(ValueError):assumption({"roe":{"value":[.1]*5}},"roe",DAY)
        with self.assertRaises(ValueError):model({}, "insurance",[],[],[],DAY,{},1,{})
    def test_insurance_forecast(self):
        f=AutoValuation();f.setUp();stock=dict(f.stock,id="A")
        def ev(value=None,**kwargs):return dict(verified=True,as_of=DAY.isoformat(),rationale="fixture",sources=["https://example.org/fixture"],value=value,**kwargs)
        ref=next(x for x in f.rows if x["unit"]=="shares" and x["end"]=="2025-12-31")
        c=ev(stock_id="A",currency="USD",shares=100,common_equity=500,period_end="2025-12-31",share_reference=dict(accession=ref["accession"],period=ref["end"],tag=ref["tag"],value=ref["value"]),input_evidence={"common_equity":ev(500)})
        sc={}
        for label,p in zip(("bear","base","bull"),(100,120,140)):
            sc[label]={k:ev(v) for k,v in dict(terminal_growth=0,premiums=[p]*5,claims=[60]*5,investment_income=[20]*5,operating_expenses=[10]*5,other_pretax_income=[0]*5,tax_rate=[.2]*5,common_distributions=[40]*5).items()}
        q=ev(stock_id="A",profile="insurance",business_model="fixture",competitive_position="fixture",material_risks=["fixture"],driver_rationale="fixture",capital_basis=c,method="residual_income",scenarios=sc)
        macro=dict(verified=True,as_of=DAY.isoformat(),risk_free=.04,equity_risk_premium=.05,source="https://example.org/macro",basis="fixture")
        with patch("engine.deep_valuation.rates",return_value=(.09,1,48)):
            m=model(stock,"insurance",f.rows,f.market,[],DAY,macro,1,{"deep_research":q})
        self.assertLess(m["scenarios"]["bear"],m["scenarios"]["base"])
        self.assertLess(m["scenarios"]["base"],m["scenarios"]["bull"])
        self.assertAlmostEqual(m["projections"]["base"]["years"][0]["net_income"],56)
