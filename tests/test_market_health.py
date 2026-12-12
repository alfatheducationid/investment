import unittest
from engine.market_health import inspect,priority,monitoring_status,repair_order
from engine.screen_production import apply_ranking
from engine.analytics import build_metrics
from engine.pipeline import State
from engine.smoke import seed,bars,facts,DAY
import tempfile
def bar(d):return dict(price_date=d,open=10,high=11,low=9,close=10,adjusted_close=10,volume=100)
class MarketHealth(unittest.TestCase):
    def setUp(self):
        self.st=dict(id="a",ticker="A")
        self.sessions=["2026-12-03","2026-12-04","2026-12-07","2026-12-08","2026-12-09"]
    def test_weekends_and_internal_gap(self):
        r=inspect(self.st,[bar(x) for x in self.sessions if x!="2026-12-07"],self.sessions)
        self.assertEqual(r["freshness"],"FRESH")
        self.assertEqual(r["gap_dates"],["2026-12-07"])
        self.assertEqual(r["history"],"GAPS")
        self.assertEqual(r["missing"],1)
    def test_leading_unknown_and_stale(self):
        r=inspect(self.st,[bar(x) for x in self.sessions[2:-1]],self.sessions)
        self.assertEqual(r["freshness"],"STALE")
        self.assertEqual(r["history"],"LEADING_UNVERIFIED")
        self.assertEqual(r["trailing"],1)
        self.assertFalse(r["leading_verified"])
        self.assertEqual(priority(r),1)
    def test_invalid_adjusted_and_missing(self):
        b=bar(self.sessions[-1]);b["adjusted_close"]=None
        r=inspect(self.st,[b],self.sessions)
        self.assertEqual(r["freshness"],"INVALID")
        self.assertEqual(r["invalid"],1)
        self.assertEqual(inspect(self.st,[],self.sessions)["freshness"],"MISSING")
    def test_monitoring_tolerance_keeps_collection_strict(self):
        sessions=["2026-12-01","2026-12-02","2026-12-03","2026-12-04","2026-12-07","2026-12-08","2026-12-09"]
        for lag,status in [(0,"LATEST"),(1,"ACCEPTABLE"),(2,"ACCEPTABLE"),(3,"STALE"),(5,"STALE"),(6,"CRITICAL")]:
            r=inspect(self.st,[bar(x) for x in sessions[:len(sessions)-lag]],sessions)
            self.assertEqual(monitoring_status(r),status)
            if lag:self.assertEqual(r["freshness"],"STALE");self.assertLess(priority(r),3)
        self.assertLess(repair_order(inspect(self.st,[bar(sessions[0])],sessions)),repair_order(inspect(self.st,[bar(sessions[-2])],sessions)))
    def test_verified_listing_date(self):
        st=dict(self.st,verified_listing_start=self.sessions[2],listing_start_verified=True)
        r=inspect(st,[bar(x) for x in self.sessions[2:]],self.sessions)
        self.assertEqual(r["expected"],3)
        self.assertEqual(r["history"],"COMPLETE")
    def test_screen_never_ranks_stale_as_current(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);ss=seed(s)
            for r in ss:
                i=int(r["id"]);s.put("market/"+r["id"],bars(i));s.put("financial/"+r["id"],facts(i))
            data=build_metrics(s,{r["id"]:r for r in ss})
            result=apply_ranking(data,DAY,expected_session=DAY.isoformat())
            self.assertEqual(result["ranked"],0)
            self.assertTrue(all(r["price_freshness"]=="STALE" for r in data))
