import unittest
from engine.analytics import fundamentals
from engine.financial_health import audit
from engine.financial_production import needs_refresh
from engine.financial import FACT_SCHEMA_VERSION
from datetime import date
from engine.smoke import facts

def fact(tag,value,year=2025,unit="USD",taxonomy="us-gaap",instant=False):
    return dict(tag=tag,value=value,unit=unit,taxonomy=taxonomy,start=None if instant else f"{year}-01-01",end=f"{year}-12-31",filed=f"{year+1}-02-01",form="10-K" if taxonomy=="us-gaap" else "20-F",accession=f"f{year}")

class MetricRepair(unittest.TestCase):
    def test_current_noncurrent_no_double_count(self):
        rows=facts(1)
        rows=[x for x in rows if x["tag"] not in ("LongTermDebt","ShortTermBorrowings")]
        rows += [fact("DebtCurrent",30,instant=True),fact("LongTermDebtNoncurrent",90,instant=True),fact("LongTermDebtCurrent",10,instant=True)]
        m=fundamentals(rows)
        self.assertAlmostEqual(m["debt_equity"],120/501)
        self.assertEqual(m["debt_basis"],"current_debt_plus_noncurrent")
    def test_missing_short_not_zero(self):
        rows=[x for x in facts(1) if x["tag"]!="ShortTermBorrowings"]
        self.assertIsNone(fundamentals(rows)["debt_equity"])
        rows.append(fact("ShortTermBorrowings",0,instant=True))
        self.assertAlmostEqual(fundamentals(rows)["debt_equity"],100/501)
    def test_native_currency_no_mixing(self):
        rows=facts(1)
        rows += [fact(t,v,y,"TWD","ifrs-full",i) for y in (2025,2026) for t,v,i in
                 (("Revenue",200+y-2025,False),("ProfitLoss",30,False),("Equity",100,True),
                  ("CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings",10,True),("LongtermBorrowings",20,True))]
        m=fundamentals(rows)
        self.assertEqual(m["currency"],"TWD")
        self.assertEqual(m["period_end"],"2026-12-31")
        self.assertAlmostEqual(m["debt_equity"],.3)
        self.assertAlmostEqual(m["roe"],.3)
        self.assertIsNone(m["operating_margin"])
    def test_loss_base_not_a_missing_source(self):
        rows=facts(1)
        for x in rows:
            if x["tag"]=="NetIncomeLoss":x["value"]=-10 if x["end"]=="2024-12-31" else -2
        m=fundamentals(rows)
        self.assertIsNone(m["net_income_growth"])
        self.assertEqual(m["earnings_growth_context"],"LOSS_NARROWED")
        self.assertEqual(m["earnings_change"],8)
        sub={"filings":{"recent":{"accessionNumber":["fixture-2025"],"form":["10-K"],"reportDate":["2025-12-31"],"filingDate":["2026-02-01"]}}}
        h=audit({"sic":"1234"},sub,rows,date(2026,12,11))
        self.assertNotIn("net_income_growth",h["missing_metrics"])
        self.assertIn("net_income_growth",h["not_applicable_metrics"])
        self.assertEqual(h["metric_status"],"INCOMPLETE")
    def test_specialist_factors_only_from_evidence(self):
        rows=facts(1)+[fact("Revenues",1000,2023),fact("NetIncomeLoss",100,2023),
                       fact("FinancingReceivableRecordedInvestmentNonaccrualStatus",5,instant=True),
                       fact("FinancingReceivableExcludingAccruedInterestBeforeAllowanceForCreditLoss",100,instant=True),
                       fact("UnderwritingIncomeLoss",20),fact("PremiumsEarnedNet",200)]
        m=fundamentals(rows)
        self.assertIsNotNone(m["normalized_earnings"])
        self.assertEqual(len(m["normalized_earnings_periods"]),3)
        self.assertEqual(m["credit_quality"],-.05)
        self.assertEqual(m["underwriting"],.1)
        self.assertIsNone(m["affo_quality"])
        self.assertIsNone(m["aum_quality"])
    def test_selective_v3_refresh(self):
        row={"data":{"fact_schema_version":"valuation-facts-v3-material-drivers"},"filing_ids":["a"]}
        h={"filing_status":"LATEST","metric_status":"INCOMPLETE","missing_metrics":["debt_equity"]}
        self.assertEqual(needs_refresh(row,h,["a"],[{}],date(2026,12,11))[0],[])
        h["missing_metrics"]=["credit_quality"]
        self.assertIn("OUTDATED_FACT_SCHEMA",needs_refresh(row,h,["a"],[{}],date(2026,12,11))[0])
