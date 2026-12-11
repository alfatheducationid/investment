import unittest
from datetime import date
from engine.financial_health import audit,retryable
from engine.analytics import fact_series
DAY=date(2026,12,11)
def fact(tag,year,acc="a",form="10-K"):
    return dict(tag=tag,taxonomy="us-gaap",unit="USD",value=10,start=f"{year}-01-01",end=f"{year}-12-31",filed=f"{year+1}-02-01",form=form,accession=acc)
class Health(unittest.TestCase):
    def test_latest_concept(self):
        rows=[fact("Revenues",2022),fact("RevenueFromContractWithCustomerExcludingAssessedTax",2025)]
        self.assertEqual(max(fact_series(rows,["Revenues","RevenueFromContractWithCustomerExcludingAssessedTax"])),"2025-12-31")
    def test_filing_accession_evidence(self):
        sub={"filings":{"recent":{"accessionNumber":["a"],"form":["10-K"],"reportDate":["2025-12-31"],"filingDate":["2026-02-01"]}}}
        stock={"sic":"1234"}
        self.assertEqual(audit(stock,sub,[fact("Revenues",2024)],DAY)["filing_status"],"STALE")
        self.assertEqual(audit(stock,sub,[fact("Revenues",2025,"b")],DAY)["filing_status"],"FILING_UNVERIFIED")
        r=audit(stock,sub,[fact("Revenues",2025)],DAY)
        self.assertEqual(r["filing_status"],"LATEST")
        self.assertEqual(r["metric_status"],"INCOMPLETE")
    def test_retry_class(self):
        self.assertTrue(retryable("stocks GET HTTP 500"))
        self.assertFalse(retryable("CIK missing"))
