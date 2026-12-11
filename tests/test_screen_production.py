import unittest,tempfile
from datetime import date
from engine.screen_production import apply_ranking,read_metrics,METRICS_VERSION
from engine.analytics import build_metrics
from engine.pipeline import State
from engine.smoke import seed,bars,facts
class ScreenProduction(unittest.TestCase):
    def test_all_names_and_provisional_ranks(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);stocks=seed(s)
            for r in stocks:
                i=int(r["id"])
                s.put("market/"+r["id"],bars(i))
                s.put("financial/"+r["id"],facts(i))
            data=build_metrics(s,{r["id"]:r for r in stocks})
            data.append(dict(stock_id="missing",ticker="MISS",sic="3571",sector=None,profile="general",fundamental_metrics={},technical_metrics={},data_errors={},challenger_features={},source_dates={"financial_period":None,"market_date":None}))
            day=date.fromisoformat(data[0]["technical_metrics"]["price_date"])
            from datetime import timedelta
            result=apply_ranking(data,day+timedelta(days=1))
            self.assertEqual(result["attempted"],13)
            self.assertEqual(result["ranked"],12)
            self.assertEqual(sorted(x["core_rank"] for x in data if x["core"] is not None),list(range(1,13)))
            self.assertEqual(data[-1]["status"],"insufficient_fundamental")
            self.assertTrue(all(not x["decision_ready"] and not x["technical_rules_approved"] for x in data))
    def test_cache_uses_only_matching_hash(self):
        class Fake:
            def download(self,m):raise AssertionError("must reuse unchanged inputs")
        st={"id":"1","ticker":"X","sic":"3571"}
        p={"metrics_version":METRICS_VERSION,"source_hashes":{"financial":"abc","market":"def"},"fundamental_metrics":{"period_end":"2025-12-31"},"technical_metrics":{"price_date":"2026-12-08"},"data_errors":{}}
        r=read_metrics(Fake(),st,{"financial/1":{"payload_sha256":"abc"},"market/1":{"payload_sha256":"def"}},p)
        self.assertEqual(r["fundamental_metrics"],p["fundamental_metrics"])
        self.assertEqual(r["technical_metrics"],p["technical_metrics"])
