import unittest
from engine.normalization import normalize
from engine.catalysts import triage
class Normalization(unittest.TestCase):
    def test_four_quarters(self):
        def row(a,b,v):
            return dict(tag="Revenues",taxonomy="us-gaap",unit="USD",start=a,end=b,value=v,filed="2026-03-01",form="10-Q",accession=b,source="fixture")
        rows=[row("2025-01-01","2025-03-31",10),row("2025-04-01","2025-06-30",20),row("2025-07-01","2025-09-30",30),row("2025-10-01","2025-12-31",40)]
        self.assertEqual(normalize(rows)["revenue"]["ttm"][0]["value"],100)
        self.assertEqual(normalize(rows[:-1])["revenue"]["ttm"],[])
    def test_news_no_inferred_sentiment(self):
        r=triage([{"headline":"Company announces earnings guidance","url":"fixture"}])[0]
        self.assertIn("earnings_or_guidance",r["event_candidates"])
        self.assertEqual(r["sentiment"],"UNASSESSED")
