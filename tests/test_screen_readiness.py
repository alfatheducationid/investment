import unittest,tempfile
from engine.analytics import build_metrics,score_metrics,percentile,curve,screen
from engine.pipeline import State
from engine.smoke import seed,bars,facts,DAY
class ScreenReadiness(unittest.TestCase):
    def test_percentile_ties(self):
        v=[0]*5+list(range(1,96))
        for x in (0,1,50,95):
            lo,hi=sorted(v)[int((len(v)-1)*.01)],sorted(v)[int((len(v)-1)*.99)]
            clip=lambda z:max(lo,min(hi,z))
            self.assertAlmostEqual(percentile(x,v),100*sum((1 if clip(y)<clip(x) else .5 if clip(y)==clip(x) else 0) for y in v)/len(v))
    def test_invalid_curves(self):
        for p in (None,[[1,2],[1,3]],[[0,0],[2,101]],[[0,0],[1,None]]):
            self.assertIsNone(curve(1,p))
    def test_coverage_and_rules(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);stocks=seed(s)
            for r in stocks:
                i=int(r["id"]);s.put("market/"+r["id"],bars(i));s.put("financial/"+r["id"],facts(i))
            result=score_metrics(build_metrics(s,{r["id"]:r for r in stocks}),{})
            self.assertTrue(all(r["fundamental"]["score"] is not None for r in result))
            self.assertTrue(all(r["status"]=="blocked_scoring_rules" and r["core"] is None for r in result))
            self.assertTrue(all(r["technical_challenger"]["status"]=="RESEARCH_ONLY" for r in result))
            with self.assertRaises(RuntimeError):screen(s,DAY)
    def test_corrupt_market_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);stocks=seed(s)
            for r in stocks:
                i=int(r["id"]);v=bars(i)
                if i==1:v[-1]["high"]=None
                s.put("market/"+r["id"],v);s.put("financial/"+r["id"],facts(i))
            result=score_metrics(build_metrics(s,{r["id"]:r for r in stocks}),{})
            self.assertEqual(len(result),12)
            self.assertEqual(result[0]["technical_metrics"],{})
            self.assertTrue(all(r["fundamental"]["score"] is not None for r in result))
