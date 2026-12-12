import unittest
from datetime import date,timedelta
from unittest.mock import patch
from engine.technical_valuation import assess_levels
from engine.analyze_production import assess_independent,run
from engine.auto_valuation import MACRO
def fixture():
    sessions=[(date(2026,1,1)+timedelta(days=i)).isoformat() for i in range(65)]
    rows=[]
    for i,d in enumerate(sessions):
        p=100+(i%10 if i%20<10 else 10-i%10)
        if i==64:p=105
        rows.append(dict(price_date=d,open=p,close=p,high=p+1,low=p-1,adjusted_close=p,volume=100,split_factor=1,dividends=0))
    return rows,sessions
class Independent(unittest.TestCase):
    def test_technical_without_financial(self):
        rows,sessions=fixture()
        class S:
            def download(self,m):return rows
        r=assess_independent(S(),"a",{"id":"a","ticker":"A"},{},[],date.fromisoformat(sessions[-1]),{"sessions":sessions,"expected_session":sessions[-1]},MACRO,1,{},[],{"market/a":{"payload_sha256":"m"}})
        self.assertEqual(r["fundamental_status"],"UNRESOLVED")
        self.assertEqual(r["technical_status"],"PROVISIONAL_LEVELS")
        self.assertGreater(r["technical_valuation"]["risk_reward"],0)
    def test_fundamental_with_stale_technical(self):
        rows,sessions=fixture()
        with patch("engine.analyze_production.assess",return_value={"stock_id":"a","status":"PROVISIONAL","intrinsic_value":120}) as f:
            class S:
                def download(self,m):return rows[:-1]
            r=assess_independent(S(),"a",{"id":"a"},{},[],date.fromisoformat(sessions[-1]),{"sessions":sessions,"expected_session":sessions[-1]},MACRO,1,{},[],{"market/a":{"payload_sha256":"m"}})
        self.assertEqual(r["fundamental_status"],"PROVISIONAL")
        self.assertEqual(r["technical_status"],"PROVISIONAL_LEVELS")
        self.assertEqual(r["technical_valuation"]["price_freshness"],"TOLERATED_LAG")
        self.assertFalse(r["technical_valuation"]["current_entry_usable"])
        f.assert_called_once()
    def test_missing_gap_and_no_fabricated_targets(self):
        rows,sessions=fixture()
        self.assertEqual(assess_levels(rows[:-3],sessions)["status"],"STALE_PRICE")
        self.assertEqual(assess_levels(rows[:30]+rows[31:],sessions)["status"],"INSUFFICIENT_HISTORY")
        monotonic=[dict(x,open=100+i,close=100+i,adjusted_close=100+i,high=101+i,low=99+i) for i,x in enumerate(rows)]
        r=assess_levels(monotonic,sessions)
        self.assertEqual(r["status"],"LEVELS_INCOMPLETE")
        self.assertIsNone(r["profit_target"])
    def test_tolerated_lag_uses_only_observed_sessions(self):
        rows,sessions=fixture()
        for lag in (1,2):
            dated=assess_levels(rows[:-lag],sessions)
            reference=assess_levels(rows[:-lag],sessions[:-lag])
            self.assertEqual(dated["price_lag_sessions"],lag)
            self.assertEqual(dated["level_as_of"],sessions[-1-lag])
            self.assertEqual(dated["price_freshness"],"TOLERATED_LAG")
            self.assertFalse(dated["decision_ready"])
            self.assertFalse(dated["current_entry_usable"])
            for k in ("status","support","resistance","risk_reward","contiguous_sessions"):
                self.assertEqual(dated.get(k),reference.get(k))
        self.assertEqual(assess_levels(rows,sessions)["price_freshness"],"FRESH")
        self.assertEqual(assess_levels(rows[:-3],sessions)["price_freshness"],"STALE")
    def test_no_rank_required(self):
        rows,sessions=fixture()
        class API:
            def capacity(self):return {"db_bytes":0}
        class S:
            api=API()
            def __init__(self):self.d={"jobs/universe-publish":{"status":"complete","generation":"g"},"universe":[{"id":"a","status":"ELIGIBLE","ticker":"A"},{"id":"b","status":"ELIGIBLE","ticker":"B"}]}
            def get(self,k,default=None):return self.d.get(k,default)
            def put(self,k,v):self.d[k]=v
            def rows(self,*a,**kw):return []
            def publish_analysis(self,rows,result,generation,previous):
                revision=dict(cycle=result["cycle"],count=len(rows),revision="new",published_at="fixture",model_version=result["model_version"])
                self.d["jobs/valuations-latest"]=revision
                self.d["jobs/analyze"]=dict(result,revision="new",published_at="fixture")
                self.d["valuation_rows"]=rows
                return revision
        s=S()
        # Existing same-date legacy result must not short-circuit the new engine.
        cycle=sessions[-1]
        s.d["jobs/valuations-latest"]={"cycle":cycle,"count":2}
        s.d["jobs/analyze"]={"cycle":cycle,"model_version":"legacy"}
        def fake(s,sid,*args):
            return dict(stock_id=sid,status="UNRESOLVED",intrinsic_value=None,technical_status="PROVISIONAL_LEVELS")
        with patch("engine.analyze_production.load_macro",return_value={}),patch("engine.analyze_production.calendar",return_value={"sessions":sessions,"expected_session":sessions[-1]}),patch("engine.analyze_production.yahoo_chart",side_effect=RuntimeError("unavailable")),patch("engine.analyze_production.assess_independent",side_effect=fake):
            r=run(s,date.fromisoformat(sessions[-1]))
        self.assertEqual(r["fundamental_attempted"],2)
        self.assertEqual(r["technical_attempted"],2)
        self.assertEqual(r["ranked_input"],0)
        self.assertEqual(r["technical_valued"],2)
        self.assertEqual(r["revision"],"new")
        self.assertEqual(s.d["jobs/valuations-latest"]["cycle"],cycle)
        self.assertTrue(all(x["model_version"]=="deep-material-drivers-v1" for x in s.d["valuation_rows"]))
