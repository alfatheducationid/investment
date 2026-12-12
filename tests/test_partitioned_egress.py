import unittest,random,gzip,json,os
from datetime import date,timedelta
from urllib.parse import unquote
from unittest.mock import patch
from engine.market_archive import build,incremental,reconstruct,pack,unpack,root_count,market_audit,evidence,compact_screen,compact_levels,validate_root
from engine.market_health import inspect,valid
from engine.technical_valuation import assess_levels
from engine.analytics import technical,profile
from engine.incremental import active_rows,delta
from engine.ingestion import canonical
from engine.supabase_state import SupabaseState
from engine.financial_evidence import build as financial_proof,usable
from engine.analyze_production import assess_independent
from engine.egress_budget import Meter,BudgetPause,reservation,run_budgeted
from engine.auto_valuation import MACRO
from engine.pipeline import batch
from test_financial_health import fact

DAY=date(2026,12,12)
ST={"id":"a","ticker":"A","sic":"3571"}
def days(start,end):
    return [(start+timedelta(days=i)).isoformat() for i in range((end-start).days) if (start+timedelta(days=i)).weekday()<5]
def fixture():
    ss=days(date(2021,12,12),DAY)
    rng=random.Random(921)
    rows=[]
    p=100
    for d in ss:
        p=round(p*(1+rng.uniform(-.025,.025)),5)
        rows.append(dict(price_date=d,open=round(p*.997,5),high=round(p*1.015,5),low=round(p*.985,5),
            close=p,adjusted_close=round(p*.971,5),volume=rng.randrange(80000,8000000),dividends=0,split_factor=1,
            source="https://query1.finance.yahoo.com/v8/finance/chart/FIX?range=5y"))
    return rows,ss

class FakeStorage:
    def __init__(self):self.objects={};self.reads=[];self.writes=[];self.sent=0
    def capacity(self,*a):return {"db_bytes":0}
    def bucket(self):pass
    def call(self,path,method="GET",data=None,headers=None):
        key=unquote(path.split("/investment-raw-private/",1)[1])
        if method=="GET":
            self.reads.append(key);blob=self.objects.get(key,b"")
            self.sent+=len(blob)
            return (200,blob) if key in self.objects else (404,b"")
        if method=="POST":
            self.writes.append(key)
            if key in self.objects:return 409,b""
            self.objects[key]=data;return 201,b""
        if method=="DELETE":self.objects.pop(key,None);return 200,b""
        raise AssertionError(method)
class State(SupabaseState):
    def __init__(self,api):
        super().__init__("collect-market",api)
        self.partitioned_market_enabled=True;self.manifests={};self.snapshots={}
    def manifest(self,k):return self.manifests.get(k)
    def upsert(self,table,conflict,rows):
        for r in rows:
            if table=="raw_storage_manifest":self.manifests[r["state_key"]]=dict(r)
            elif table=="market_data":self.snapshots[r["stock_id"]]=r
            else:raise AssertionError(table)
    def restart(self):
        other=State(self.api);other.manifests=self.manifests;other.snapshots=self.snapshots;return other

class PartitionTests(unittest.TestCase):
    def test_full_reconstruction_revision_and_rollover(self):
        rows,ss=fixture()
        rev=dict(rows[4],close=rows[4]["close"]*.999)
        rows=rows+delta("yahoo_daily",[rev],rows)
        store={}
        def write(pairs):
            m,b=pack(pairs,"cold",len(pairs));store[m["object_path"]]=b;return m
        root=build(rows,DAY,write)
        read=lambda m:unpack(m,store[m["object_path"]])
        self.assertEqual(reconstruct(root,read),active_rows("yahoo_daily",rows,DAY))
        self.assertEqual(market_audit(root,ST,ss,"sha"),inspect(ST,rows,ss,"sha"))
        day=DAY+timedelta(days=3)
        new=dict(rows[-2],price_date="2026-12-14",close=rows[-2]["close"])
        result=incremental(root,[new],day);self.assertIsNotNone(result)
        nr,count=result
        self.assertEqual(count,1)
        expected=active_rows("yahoo_daily",rows+delta("yahoo_daily",[new],rows),day)
        self.assertEqual(reconstruct(nr,read),expected)
        self.assertEqual(root_count(nr),len(expected))
        self.assertEqual(nr["cold"],root["cold"])
        self.assertIsNone(incremental(root,[dict(new,dividends=.5)],day))
        self.assertIsNone(incremental(root,[dict(rows[-2],adjusted_close=999)],day))
        self.assertIsNone(incremental(root,[new],date(2027,1,4)))
        self.assertIsNone(incremental(root,[rows[0]],day))
        bad=dict(root,cold_dates=root["cold_dates"][:-1])
        with self.assertRaises(RuntimeError):validate_root(bad)
        m=root["cold"];store[m["object_path"]]=b"bad"
        with self.assertRaises((RuntimeError,OSError,EOFError)):reconstruct(root,read)
    def test_compact_screen_technical_exact_current_and_stale(self):
        rows,ss=fixture();root=build(rows,DAY,lambda p:pack(p,"cold",len(p))[0])
        m,_=pack(root,"v3/market/a/root",root_count(root));p=evidence(root,ss,m["payload_sha256"])
        self.assertIsNotNone(p)
        self.assertEqual(compact_screen(p,m,ss),(technical(rows),0))
        self.assertEqual(compact_levels(p,m,ss),assess_levels(rows,ss))
        later=ss+["2026-12-14","2026-12-15"]
        self.assertEqual(compact_screen(p,m,later),(technical(rows),2))
        self.assertEqual(compact_levels(p,m,later),assess_levels(rows,later))
        self.assertIsNone(compact_screen(p,dict(m,payload_sha256="changed"),ss))
    def test_actual_adapter_writes_and_reads_only_hot_on_incremental(self):
        rows,ss=fixture();api=FakeStorage();s=State(api)
        calls=[]
        def pull(full):calls.append(full);return rows
        s.collect_partitioned_market(ST,DAY,pull,expected_session=ss[-1],sessions=ss)
        self.assertEqual(calls,[True])
        # Legacy collector also stores delta's canonical ordering, not raw
        # provider chronological ordering. Compare against that exact sequence.
        legacy=active_rows("yahoo_daily",delta("yahoo_daily",rows,[]),DAY)
        m=s.manifest("market/a");self.assertEqual(s.download(m),legacy)
        cold=s._read_object(m)["cold"]["object_path"]
        fresh=s.restart();api.reads.clear();api.writes.clear();calls.clear()
        new=dict(rows[-1],price_date="2026-12-14")
        def inc(full):calls.append(full);return rows[-20:]+[new]
        day=date(2026,12,15);ss2=ss+["2026-12-14"]
        out=fresh.collect_partitioned_market(ST,day,inc,expected_session=ss2[-1],sessions=ss2)
        self.assertEqual(calls,[False]);self.assertEqual(out["new"],1)
        self.assertNotIn(cold,api.reads);self.assertNotIn(cold,api.writes)
        self.assertEqual(len(api.reads),2) # old hot root, verified new root
        m2=fresh.manifest("market/a")
        expected=active_rows("yahoo_daily",legacy+delta("yahoo_daily",[new],legacy),day)
        self.assertEqual(fresh.market_audit(m2,ST,ss2),inspect(ST,expected,ss2,m2["payload_sha256"]))
        self.assertEqual(fresh.download(m2),expected)
        self.assertIn("market_evidence",fresh.snapshots["a"]["data"])
    def test_no_deep_research_compact_analysis_equivalence(self):
        rows,ss=fixture()
        root=build(rows,DAY,lambda p:pack(p,"cold",len(p))[0]);m,_=pack(root,"v3/market/a/root",root_count(root))
        fm={"payload_sha256":"facts"};manifests={"market/a":m,"financial/a":fm}
        facts=[fact("Revenues",2025)]
        mp=evidence(root,ss,m["payload_sha256"]);fp=financial_proof(ST,facts,DAY,"facts")
        class Reader:
            def __init__(self):self.calls=[]
            def download(self,m):self.calls.append(m);return rows if m is manifests["market/a"] else facts
        args=("a",ST,{},rows,DAY,{"sessions":ss,"expected_session":ss[-1]},MACRO,1,{},[],manifests)
        full=Reader();a=assess_independent(full,*args)
        compact=Reader();b=assess_independent(compact,*args,mp,fp)
        self.assertEqual(a,b);self.assertEqual(len(full.calls),2);self.assertEqual(compact.calls,[])
        self.assertFalse(usable(fp,dict(fm,payload_sha256="new"),ST,profile(ST),DAY))
        if fp["next_boundary"]:self.assertFalse(usable(fp,fm,ST,profile(ST),date.fromisoformat(fp["next_boundary"])))
    def test_budget_pause_preserves_checkpoint_and_unknown_is_uncached(self):
        m=Meter();m.observe(17,"HIT");m.observe(31,"MISS");m.observe(12,"")
        self.assertEqual(m.snapshot(),{"cached":17,"uncached":43})
        m.cap={"cached":100,"uncached":43}
        with self.assertRaises(BudgetPause):m.permit()
        used,res=reservation("collect-market",{"cycle":"x","used":{"cached":10,"uncached":20},"reserved":{"cached":30,"uncached":40}},"x")
        self.assertEqual(used,{"cached":40,"uncached":60})
        class S:
            stage="collect-market"
            def __init__(self):self.api=type("API",(),{"egress_meter":Meter()})();self.d={}
            def get(self,k,default=None):return self.d.get(k,default)
            def put(self,k,v):self.d[k]=v
        s=S();key="jobs/egress-budget-collect-market"
        with patch.dict(os.environ,{"EGRESS_BUDGET_ENABLED":"1","EGRESS_CYCLE_ID":"fixture"}):
            self.assertEqual(run_budgeted(s,lambda:self.fail("missing baseline"))["status"],"PAUSED_BUDGET")
            s.d[key]={"cycle":"fixture","baseline_verified":True,"used":{},"reserved":{}}
            def work():
                s.api.egress_meter.observe(200_000_000);s.api.egress_meter.permit()
            self.assertEqual(run_budgeted(s,work)["status"],"PAUSED_BUDGET")
            self.assertEqual(s.d[key]["used"]["uncached"],200_000_000)
    def test_compact_checkpoint_rpc_requires_true(self):
        s=SupabaseState("test",FakeStorage())
        with patch.dict(os.environ,{"CHECKPOINT_RPC_ENABLED":"1"}),patch.object(s.api,"call",return_value=(200,b"true")) as call:
            s.save_job("fixture",{"a":1});self.assertEqual(call.call_count,1)
        with patch.dict(os.environ,{"CHECKPOINT_RPC_ENABLED":"1"}),patch.object(s.api,"call",return_value=(200,b"false")):
            with self.assertRaises(RuntimeError):s.save_job("fixture",{"a":1})
    def test_news_checkpoint_batching(self):
        class S:
            def __init__(self):self.d={};self.writes=0
            def get(self,k,default=None):return self.d.get(k,default)
            def put(self,k,v):self.d[k]=v;self.writes+=1
        s=S();stocks={str(i):{"id":str(i)} for i in range(1000)}
        r=batch(s,"collect-news",DAY,lambda *a:{},stocks)
        self.assertEqual(r["processed"],1000);self.assertEqual(r["pending"],0)
        self.assertLessEqual(s.writes,12)

    def test_news_only_upserts_incoming(self):
        from engine.news import collect_news
        class S:
            def __init__(self):self.w=[]
            def news_ids(self,*a):return ["old"]
            def put(self,k,v):self.w.append((k,v))
            def get(self,*a):raise AssertionError("must not download prior articles")
        s=S()
        xml='<rss><channel><item><title>Fixture</title><link>https://example.com/new</link><pubDate>Fri, 11 Dec 2026 00:00:00 GMT</pubDate></item></channel></rss>'
        with patch("engine.news.fetch",return_value=xml):r=collect_news(s,ST,DAY)
        self.assertEqual(r["new"],1);self.assertEqual(r["retained"],2);self.assertEqual(len(s.w),1);self.assertEqual(len(s.w[0][1]),1)
