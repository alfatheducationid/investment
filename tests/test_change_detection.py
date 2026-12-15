import unittest
from datetime import date
from unittest.mock import patch
from engine.market_health import clean_session,run_batch,VERSION
from engine.change_detection import research_unchanged,next_time_recheck,manifest_identity
from engine.financial_production import run, VERSION as FINANCIAL_VERSION
from test_financial_production import Memory,DAY

class Changes(unittest.TestCase):
    def test_market_no_audit_when_clean(self):
        cal={"expected_session":"2026-12-10","window_start":"2021-12-11","calendar_source":"calendar"}
        job={"last_market_session":"2026-12-10","pending":[]}
        old=dict(version=VERSION,generation="g",eligible=1,audited=1,calendar=cal,
            repair={"status":"DONE","pending":0,"unresolved":0},freshness={"FRESH":1},history={"COMPLETE":1},
            internal_missing_bars=0,trailing_missing_bars=0,invalid_bars=0,audit_id="x")
        s=Memory();s.d.update({"jobs/market-health":old,"jobs/collect-market":job})
        with patch("engine.market_health.calendar",return_value=cal),patch("engine.market_health.audit") as audit:
            result=run_batch(s,{"a":{"id":"a"}},DAY)
            audit.assert_not_called()
        self.assertEqual(result["status"],"UP_TO_DATE")
        self.assertFalse(clean_session(old,job,dict(cal,expected_session="2026-12-11"),"g",1))
        self.assertFalse(clean_session(dict(old,invalid_bars=1),job,cal,"g",1))
        self.assertFalse(clean_session(old,dict(job,pending=["a"]),cal,"g",1))
        self.assertFalse(clean_session(old,job,cal,"new",1))
    def test_financial_completed_no_write(self):
        s=Memory();s.d["jobs/collect-financial"]={"engine_version":FINANCIAL_VERSION,"fact_schema_version":__import__("engine.financial",fromlist=["FACT_SCHEMA_VERSION"]).FACT_SCHEMA_VERSION,"generation":"g","cycle":DAY.isoformat(),"phase":"COMPLETE","check_pending":[],"refresh_pending":{},"pending":[],"check_results":{"a":{"status":"CHECKED"}},"results":{"a":{"status":"CHECKED"}}}
        with patch.object(s,"put") as write,patch("engine.financial_production.check_one") as check:
            r=run(s,{"a":{"id":"a"}},DAY)
            write.assert_not_called();check.assert_not_called()
        self.assertEqual(r["status"],"UP_TO_DATE")
    def test_research_fingerprint_and_expiry(self):
        j={"cycle":"2026-12-11","input_fingerprint":"a","next_time_recheck":"2026-12-15"}
        p={"cycle":"2026-12-11"}
        self.assertTrue(research_unchanged(j,p,"a",date(2026,12,12)))
        self.assertFalse(research_unchanged(j,p,"b",DAY))
        self.assertFalse(research_unchanged(j,p,"a",date(2026,12,15)))
        self.assertFalse(research_unchanged(dict(j,input_read_errors=1),p,"a"))
        self.assertFalse(research_unchanged(j,{"cycle":"2026-12-10"},"a"))
        self.assertNotEqual(manifest_identity({"market/a":{"payload_sha256":"1"}}),manifest_identity({"market/a":{"payload_sha256":"2"}}))
    def test_age_boundary(self):
        self.assertEqual(next_time_recheck(DAY,[{"price_date":"2026-12-04"}],[],{"as_of":"2026-12-01"},{}),"2026-12-12")
    def test_old_daily_bars_do_not_force_daily_rebuild(self):
        rows=[{"price_date":"2026-10-02","adjusted_close":10},{"price_date":"2026-10-31","adjusted_close":10},{"price_date":"2026-12-10","adjusted_close":10}]
        self.assertEqual(next_time_recheck(DAY,rows,[],{"as_of":"2026-12-01"},{}),"2026-12-18")
