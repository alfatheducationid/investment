import unittest
from unittest.mock import patch
from datetime import date
from engine.production import run
from engine import pipeline
class Memory:
    def __init__(self):
        self.d={"jobs/universe-publish":{"status":"complete"},"jobs/universe-classification":{"status":"VERIFIED","classification_version":pipeline.ELIGIBILITY_VERSION},"jobs/collection-release":{"status":"RELEASED","classification_version":pipeline.ELIGIBILITY_VERSION},"universe":[dict(id=str(i),status="ELIGIBLE",ticker="FIX") for i in range(1300)]}
    def get(self,k,default=None):return self.d.get(k,default)
    def put(self,k,v):self.d[k]=v
    def expire_news(self,d):pass
class Production(unittest.TestCase):
    def test_gate(self):
        s=Memory();s.d["jobs/collection-release"]={}
        self.assertEqual(run(s,"collect-financial",date(2026,12,8))["status"],"GATED")
    def test_direct_resume(self):
        s=Memory();day=date(2026,12,8)
        seen=[]
        def fake(s,r,d):
            seen.append(r["id"]);return {}
        with patch.dict("engine.production.COLLECTORS",{"collect-financial":fake}):
            a=run(s,"collect-financial",day)
            self.assertEqual(a["processed"],1000)
            self.assertEqual(a["pending"],300)
            b=run(s,"collect-financial",day)
            self.assertEqual(b["processed"],300)
            self.assertTrue(b["initial_complete"])
            self.assertEqual(run(s,"collect-financial",day)["status"],"UP_TO_DATE")
        self.assertEqual(len(seen),len(set(seen)))
    def test_weekly_universe_only(self):
        s=Memory()
        with patch("engine.pipeline.universe",return_value={"total":1300}) as u:
            self.assertEqual(run(s,"universe",date(2026,12,8)),{"total":1300})
            u.assert_called_once_with(s)
