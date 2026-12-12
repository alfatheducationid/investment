import unittest
from datetime import date
from engine.issuer_research import collect,excerpts
from engine.assumption_generation import scale_series,recent_ytd,generate
DAY=date(2026,12,12)
class Research(unittest.TestCase):
    def test_extract_and_reuse(self):
        text="<p>Our business provides products and services to customers and our principal activities generate revenue from sales.</p><p>We face competition from other suppliers and material risk from market uncertainty and adverse changes.</p>"
        ref={"accession":"test","url":"https://www.sec.gov/Archives/edgar/data/1/000000000126000001/a.htm","filed":"2026-02-01"}
        r=collect({"annual":ref},{},DAY,reader=lambda _:text)
        self.assertEqual(r["status"],"EXTRACTED_EVIDENCE")
        self.assertTrue(r["documents"]["annual"]["passages"]["competition"])
        def fail(_):raise AssertionError("cache was not reused")
        self.assertEqual(collect({"annual":ref},r,DAY,reader=fail)["documents"],r["documents"])
    def test_research_not_assumed(self):
        with self.assertRaisesRegex(ValueError,"PRIMARY_FILING"):
            generate({},"general",[],[],DAY,1,{}, {},{})
        with self.assertRaisesRegex(ValueError,"SPECIALIST"):
            generate({},"reit",[],[],DAY,1,{}, {},{})
    def test_recent_dispersion_not_historical_extremes(self):
        a=scale_series([.1,.2,.3,.15])
        self.assertAlmostEqual(a[1],.175)
        self.assertLessEqual(a[0],a[1]);self.assertLessEqual(a[1],a[2])
    def test_ytd_bridge(self):
        def r(start,end,value,form,filed):
            return dict(taxonomy="us-gaap",tag="Revenues",unit="USD",start=start,end=end,value=value,form=form,filed=filed)
        annual=r("2025-01-01","2025-12-31",100,"10-K","2026-02-01")
        current=r("2026-01-01","2026-09-30",85,"10-Q","2026-11-01")
        prior=r("2025-01-01","2025-09-30",75,"10-Q","2025-11-01")
        result=recent_ytd([annual,current,prior],{"2025-12-31":annual},DAY)
        self.assertEqual(result["value"],110)
