import unittest
from datetime import date
from engine.filing_evidence import references
class FilingEvidence(unittest.TestCase):
    def test_references_only(self):
        sub={"cik":123,"sic":"6311","sicDescription":"Life Insurance","filings":{"recent":{"accessionNumber":["0000000123-26-000001","0000000123-26-000002","0000000123-26-000003"],"form":["10-K","10-Q","8-K"],"reportDate":["2025-12-31","2026-09-30","2026-11-01"],"filingDate":["2026-02-01","2026-11-01","2026-11-02"],"primaryDocument":["annual.htm","quarter.htm","event.htm"]}}}
        r=references(sub,date(2026,12,12))
        self.assertEqual(r["status"],"REFERENCES_AVAILABLE")
        self.assertEqual(r["annual"]["url"],"https://www.sec.gov/Archives/edgar/data/123/000000012326000001/annual.htm")
        self.assertEqual(r["interim"]["review_status"],"SOURCE_REFERENCE_ONLY")
        self.assertEqual(r["event_count"],1)
