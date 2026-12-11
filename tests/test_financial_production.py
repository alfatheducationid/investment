import unittest
from datetime import date
from unittest.mock import patch
from engine.financial_production import run,check_one,needs_refresh
from engine.financial import FACT_SCHEMA_VERSION
from test_financial_health import fact
DAY=date(2026,12,11)
SUB={"filings":{"recent":{"accessionNumber":["a"],"form":["10-K"],"reportDate":["2025-12-31"],"filingDate":["2026-02-01"]}}}
class Memory:
    def __init__(self):
        self.d={"jobs/universe-publish":{"generation":"g"},"jobs/collect-financial":{"initial_complete":True,"pending":[],"attempted_initial":["a","b"]}}
        self.saved=[]
    def get(self,k,default=None):return self.d.get(k,default)
    def put(self,k,v):self.d[k]=v
    def one(self,table,params):
        return {"data":{"fact_schema_version":FACT_SCHEMA_VERSION},"filing_ids":["a"]}
    def save_financial_health(self,sid,health,metrics=None):self.saved.append((sid,health,metrics))
class TwoPhase(unittest.TestCase):
    def test_current_archive_no_redownload(self):
        s=Memory();s.d["financial/a"]=[fact("Revenues",2025)]
        with patch("engine.pipeline.submissions",return_value=SUB),patch("engine.pipeline.sec_facts") as pull:
            r=check_one(s,{"id":"a","cik":1,"sic":"1234"},DAY)
        self.assertEqual(r["filing_status"],"LATEST")
        self.assertEqual(r["refresh_reasons"],[])
        self.assertEqual(len(s.saved),1)
        pull.assert_not_called()
    def test_migration_all_checks_then_selective_refresh(self):
        s=Memory();calls=[]
        def check(s,st,day):
            calls.append(("check",st["id"]))
            return dict(status="CHECKED",refresh_reasons=["NEW_SEC_FILING"] if st["id"]=="b" else [],refresh_key="k")
        def refresh(s,st,day,key):
            calls.append(("refresh",st["id"]))
            return dict(status="REFRESHED")
        stocks={k:{"id":k} for k in ("a","b")}
        with patch("engine.financial_production.check_one",side_effect=check),patch("engine.financial_production.refresh_one",side_effect=refresh):
            r=run(s,stocks,DAY,limit=1,workers=1)
            self.assertEqual(run(s,stocks,DAY,workers=1)["processed"],0)
        self.assertEqual(calls,[("check","a"),("check","b"),("refresh","b")])
        self.assertEqual(r["pending"],0)
        self.assertEqual(r["refreshed"],1)
    def test_transient_pending(self):
        s=Memory()
        with patch("engine.financial_production.check_one",side_effect=RuntimeError("stocks GET HTTP 500")):
            r=run(s,{"a":{"id":"a"}},DAY,workers=1)
        self.assertEqual(r["check_pending"],1)
        self.assertEqual(r["retryable"],1)
    def test_new_filing_requires_refresh(self):
        row={"data":{"fact_schema_version":FACT_SCHEMA_VERSION},"filing_ids":["a"]}
        h={"filing_status":"LATEST","metric_status":"INCOMPLETE"}
        self.assertIn("NEW_SEC_FILING",needs_refresh(row,h,["a","b"],[{}],DAY)[0])
