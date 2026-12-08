import unittest
from datetime import date
from engine.collection_release import pilot_gate,due
class Release(unittest.TestCase):
    def test_no_activation_before_complete(self):
        self.assertEqual(pilot_gate({}),"PILOT_NOT_COMPLETE")
        self.assertEqual(pilot_gate({"complete":True,"cohort":["1"],"results":{}}),"PILOT_COVERAGE_MISMATCH")
    def test_gate_exact_coverage_and_failures(self):
        ids=[str(i) for i in range(100)]
        p={"complete":True,"cohort":ids,"results":{k:{t:{"status":"OK"} for t in ("market","financial","news")} for k in ids}}
        self.assertEqual(pilot_gate(p),"PASS")
        p["results"]["0"]["financial"]["status"]="FAILED"
        self.assertEqual(pilot_gate(p),"PILOT_SOURCE_FAILURES_REVIEW_REQUIRED")
    def test_initial_and_incremental_due(self):
        d=date(2026,12,8)
        j={"initial_complete":True,"attempted_initial":["a"],"cycle":"2026-12-08","pending":[]}
        self.assertFalse(due(j,d,["a"],"2026-12-07","2026-12-07"))
        self.assertTrue(due(j,d,["a","b"],"2026-12-07","2026-12-07"))
        self.assertTrue(due(j,d,["a"],"2026-12-07","2026-12-04"))
        self.assertFalse(due(j,d,["a"]))
        self.assertTrue(due(j,date(2026,12,9),["a"]))
