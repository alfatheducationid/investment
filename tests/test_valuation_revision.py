import unittest,json
from unittest.mock import patch
from engine.supabase_state import SupabaseState
from engine.change_detection import research_unchanged
from datetime import date
class Revision(unittest.TestCase):
    def state(self,fail=False):
        s=SupabaseState.__new__(SupabaseState);s.stage="analyze"
        class API:
            def capacity(self):return {"db_bytes":0}
            def call(self,path,method,body,headers):
                args=json.loads(body);self.args=args
                if fail:return 500,b""
                revision={"cycle":"2026-12-12","count":1,"revision":args["p_run"],"published_at":"fixture","model_version":"deep"}
                s.d["valuations-latest"]=revision;s.d["analyze"]={"revision":args["p_run"]}
                return 200,json.dumps(revision).encode()
        s.api=API();s.d={"valuations-latest":{"cycle":"2026-12-12","count":1},"analyze":{"model_version":"legacy"}}
        s.job=lambda k,default=None:s.d.get(k,default)
        s.rest=lambda *a,**kw:[]
        s.upsert=lambda table,conflict,rows:s.d.update({r["job_name"]:r["checkpoint"] for r in rows})
        return s
    def test_atomic_publish_success(self):
        s=self.state();prior=s.d["valuations-latest"].copy()
        r=s.publish_analysis([{"stock_id":"a"}],{"cycle":"2026-12-12","model_version":"deep"},"g",prior)
        self.assertEqual(r["model_version"],"deep")
        self.assertEqual(s.api.args["p_expected_pointer"],prior)
        self.assertEqual(s.api.args["p_chunks"],1)
    def test_failed_rpc_retains_prior(self):
        s=self.state(True);prior=s.d["valuations-latest"].copy()
        with self.assertRaises(RuntimeError):s.publish_analysis([{"stock_id":"a"}],{"cycle":"2026-12-12","model_version":"deep"},"g",prior)
        self.assertEqual(s.d["valuations-latest"],prior)
        self.assertEqual(s.d["analyze"]["model_version"],"legacy")
    def test_same_date_fingerprint(self):
        p={"cycle":"2026-12-12","revision":"r"}
        j={"cycle":p["cycle"],"input_fingerprint":"one","next_time_recheck":"2026-12-13"}
        self.assertTrue(research_unchanged(j,p,"one",date(2026,12,12)))
        self.assertFalse(research_unchanged(j,p,"two",date(2026,12,12)))
