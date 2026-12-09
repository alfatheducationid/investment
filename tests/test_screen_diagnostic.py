import unittest,tempfile
from engine.screen_diagnostic import summarize
from engine.analytics import build_metrics
from engine.pipeline import State
from engine.smoke import seed,bars,facts
class Diagnostic(unittest.TestCase):
    def test_coverage_no_rank(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);stocks=seed(s)
            for r in stocks:
                i=int(r["id"])
                s.put("market/"+r["id"],bars(i))
                s.put("financial/"+r["id"],facts(i))
            data=build_metrics(s,{r["id"]:r for r in stocks})
            result=summarize(data)
            self.assertEqual(result["assessed"],12)
            self.assertEqual(result["both_available"],12)
            self.assertTrue(all(r["core"] is None for r in data))
            self.assertIsNone(s.get("jobs/screen"))
