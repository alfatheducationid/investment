import unittest,gzip,hashlib,json
from datetime import date
from unittest.mock import patch
from engine.ingestion import canonical
from engine.supabase_state import SupabaseState
from engine.market_health import inspect,roll_audit,completed_attempts,VERSION
from engine.financial_production import reusable_health,check_one,proof_code
from engine.financial import FACT_SCHEMA_VERSION
from engine.analytics import profile,PROFILES
from engine import pipeline
from test_financial_production import SUB,DAY
from test_financial_health import fact

def bar(d):return dict(price_date=d,open=10,close=10,high=11,low=9,adjusted_close=10,volume=100)
class FakeAPI:
    def __init__(self,blob):self.blob=blob;self.calls=0
    def capacity(self,*a):return {}
    def bucket(self):pass
    def call(self,path,*a,**k):
        self.calls+=1
        return 200,self.blob

class Egress(unittest.TestCase):
    def test_verified_archive_cache_and_mutation_isolation(self):
        rows=[bar("2026-12-10")];raw=canonical(rows);blob=gzip.compress(raw,mtime=0)
        api=FakeAPI(blob);s=SupabaseState("test",api)
        m=dict(object_path="fixture",payload_sha256=hashlib.sha256(raw).hexdigest(),compressed_bytes=len(blob),record_count=1)
        first=s.download(m);first[0]["close"]=999
        for _ in range(9):self.assertEqual(s.download(m),rows)
        self.assertEqual(api.calls,1);self.assertEqual(s.archive_egress_bytes,len(blob));self.assertEqual(s.archive_cache_hits,9)
        with self.assertRaisesRegex(RuntimeError,"hash mismatch"):s.download(dict(m,payload_sha256="bad"))
        self.assertEqual(api.calls,2)
        self.assertEqual(s.download(m,force_remote=True),rows)
        self.assertEqual(api.calls,3)
    def test_checkpoint_one_response_validated(self):
        s=SupabaseState("test",FakeAPI(b""))
        with patch.object(s,"rest",return_value=[dict(job_name="x",checkpoint={"a":1})]) as rest,patch.object(s,"job") as read:
            s.save_job("x",{"a":1});rest.assert_called_once();read.assert_not_called()
        with patch.object(s,"rest",return_value=[dict(job_name="x",checkpoint={"a":2})]):
            with self.assertRaisesRegex(RuntimeError,"readback mismatch"):s.save_job("x",{"a":1})
    def test_rolling_exact_equivalence(self):
        prev=["2026-12-03","2026-12-04","2026-12-07","2026-12-08","2026-12-09"]
        cur=prev[1:]+["2026-12-10","2026-12-11"]
        for stock in [dict(id="a",ticker="A"),dict(id="a",ticker="A",listing_start_verified=True,verified_listing_start=prev[0])]:
            for rows in [[bar(x) for x in prev],[bar(x) for x in prev if x!=prev[2]],[bar(x) for x in prev[:-1]],[dict(bar(x),adjusted_close=None) if x==prev[2] else bar(x) for x in prev]]:
                old=inspect(stock,rows,prev,"sha")
                self.assertEqual(roll_audit(stock,old,prev,cur,"sha"),inspect(stock,rows,cur,"sha"))
                self.assertIsNone(roll_audit(stock,old,prev,cur,"changed"))
        stock=dict(id="a",ticker="A")
        old=inspect(stock,[bar(x) for x in prev]+[bar(cur[-1])],prev,"sha")
        self.assertIsNone(roll_audit(stock,old,prev,cur,"sha"))
    def test_filing_proof_requires_identical_inputs(self):
        stock=dict(id="a",cik=1,sic="1234")
        from engine.financial_health import audit
        facts=[fact("Revenues",2025)]
        health=audit(stock,SUB,facts,DAY)
        health["archive_proof"]=dict(version=1,code=proof_code(),hash="sha",audited_day=DAY.isoformat(),max_filed="2026-02-01",annual_matched=True,stock_context=pipeline.digest([profile(stock),{}]))
        from engine.financial_evidence import build
        health["valuation_context_proof"]=build(stock,facts,DAY,"sha")
        row=dict(data=dict(fact_schema_version=FACT_SCHEMA_VERSION,health=health,annual_metrics={}),filing_ids=["a"])
        self.assertIsNotNone(reusable_health(row,{"payload_sha256":"sha"},stock,SUB,["a"],DAY))
        self.assertIsNone(reusable_health(row,{"payload_sha256":"changed"},stock,SUB,["a"],DAY))
        self.assertIsNone(reusable_health(row,{"payload_sha256":"sha"},stock,SUB,["a","new"],DAY))
        with patch("engine.financial_production.proof_code",return_value="changed"):
            self.assertIsNone(reusable_health(row,{"payload_sha256":"sha"},stock,SUB,["a"],DAY))
        class S:
            def one(self,*a):return row
            def manifest(self,*a):return {"payload_sha256":"sha"}
            def download(self,*a):raise AssertionError("unchanged filing must not download")
            def save_financial_health(self,*a):pass
        with patch("engine.pipeline.submissions",return_value=SUB):
            self.assertEqual(check_one(S(),stock,DAY)["refresh_reasons"],[])
    def test_completed_session_does_not_republish(self):
        cal=dict(expected_session="2026-12-11",calendar_source="XNYS",sessions=["2026-12-10","2026-12-11"])
        old=dict(version=VERSION,generation="g",eligible=2,audited=2,calendar=cal,audit_sessions=cal["sessions"],repair=dict(status="UNRESOLVED",pending=0,attempted=2,unresolved=1))
        job=dict(market_health_session="2026-12-11",last_attempted_market_session="2026-12-11",pending=[])
        retry=dict(session="2026-12-11",generation="g",attempted=["a","b"])
        self.assertTrue(completed_attempts(old,job,retry,cal,"g",2))
        self.assertFalse(completed_attempts(old,dict(job,pending=["a"]),retry,cal,"g",2))
        self.assertFalse(completed_attempts(old,job,retry,dict(cal,expected_session="2026-12-14"),"g",2))
