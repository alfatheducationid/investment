import unittest,tempfile
from datetime import date
from engine.pipeline import State,batch,run_collection,BATCH
from engine.analytics import percentile,PROFILES,value_model
from engine.news import parse_feed
class PipelineTests(unittest.TestCase):
    def test_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);day=date(2026,12,8)
            self.assertEqual(BATCH,1000)
            s.put("universe",[dict(id=str(i),status="ELIGIBLE") for i in range(1237)])
            seen=[]
            def fn(s,r,day):
                seen.append(r["id"]);return {"id":r["id"]}
            first=batch(s,"collect-market",day,fn)
            self.assertEqual(first["pending"],237)
            self.assertEqual(first["processed"],1000)
            second=batch(State(d),"collect-market",day,fn)
            self.assertTrue(second["initial_complete"])
            self.assertEqual(second["processed"],237)
            self.assertEqual(len(set(seen)),1237)
            self.assertEqual(len(seen),1237)
            self.assertEqual(len(s.get("jobs/collect-market")["attempted_initial"]),1237)
    def test_maintenance_drains_full_universe(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);day=date(2026,12,8)
            s.put("universe",[dict(id=str(i),status="ELIGIBLE") for i in range(237)])
            fn=lambda s,r,day:{"id":r["id"]}
            for _ in range(3):run_collection(s,"collect-market",day,fn)
            r=run_collection(s,"collect-market",date(2026,12,9),fn)
            self.assertEqual(r["pending"],0)
            self.assertEqual(r["results"],{"OK":237})
    def test_news_initial_drains(self):
        with tempfile.TemporaryDirectory() as d:
            s=State(d);s.put("universe",[dict(id=str(i),status="ELIGIBLE") for i in range(203)])
            r=run_collection(s,"collect-news",date(2026,12,8),lambda s,r,day:{})
            self.assertEqual(r["pending"],0)
            self.assertEqual(r["results"],{"OK":203})
    def test_weights(self):
        self.assertTrue(all(sum(w.values())==100 for w in PROFILES.values()))
        self.assertGreater(percentile(9,list(range(10))),percentile(1,list(range(10))))
    def test_missing_model(self):
        with self.assertRaises(ValueError):value_model({})
    def test_news_retention(self):
        xml='<rss><channel><item><title>Recent</title><link>https://example.com/a</link><pubDate>Tue, 08 Dec 2026 00:00:00 GMT</pubDate></item><item><title>Old</title><link>https://example.com/b</link><pubDate>Wed, 01 Jul 2026 00:00:00 GMT</pubDate></item></channel></rss>'
        self.assertEqual(len(parse_feed(xml,date(2026,12,8))),1)
