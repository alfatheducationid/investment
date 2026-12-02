import unittest
from engine.sources import parse_directory
from engine.market import normalize_chart
from engine.financial import extract_facts

class TestCollection(unittest.TestCase):
    def test_listing_flags(self):
        raw=("Symbol|Security Name|Test Issue|ETF\n"
             "ABC|ABC Inc|N|N\n"
             "ETF|Fund|N|Y\n"
             "TEST|Test|Y|N\n"
             "File Creation Time: now|||\n")
        rows=parse_directory(raw,True)
        self.assertEqual([r["ticker"] for r in rows],["ABC","ETF"])
        self.assertEqual(rows[0]["asset_type"],"unclassified")
        self.assertEqual(rows[1]["asset_type"],"etf")
    def test_other_exchanges(self):
        raw=("ACT Symbol|Security Name|Exchange|ETF|Test Issue\n"
             "ABC|ABC Inc|N|N|N\n"
             "DEF|DEF Inc|A|N|N\n"
             "XYZ|Other|P|N|N\n")
        self.assertEqual([r["exchange"] for r in parse_directory(raw,False)],["NYSE","NYSE American"])
    def chart(self):
        return {"chart":{"error":None,"result":[{
            "meta":{"symbol":"ABC","exchangeTimezoneName":"America/New_York","currency":"USD"},
            "timestamp":[1704205800,1704292200],
            "indicators":{"quote":[{"open":[10,None],"high":[12,None],"low":[9,None],"close":[11,None],"volume":[100,None]}]},
            "events":{"dividends":{"x":{"date":1704205800,"amount":.2}},
                      "splits":{"x":{"date":1704205800,"numerator":2,"denominator":1}}}
        }]}}
    def test_missing_bar_and_actions(self):
        r=normalize_chart(self.chart(),"ABC","fixture")
        self.assertEqual(len(r["rows"]),1)
        self.assertEqual(len(r["gap_dates"]),1)
        self.assertIsNone(r["rows"][0]["adjusted_close"])
        self.assertEqual(r["rows"][0]["dividends"],.2)
        self.assertEqual(r["rows"][0]["split_factor"],2)
    def test_symbol_mismatch(self):
        with self.assertRaises(ValueError):
            normalize_chart(self.chart(),"DEF","fixture")
    def test_facts_preserve_units_duration_and_revisions(self):
        fact={"start":"2024-01-01","end":"2024-06-30","filed":"2024-08-01","form":"10-Q","val":100,"fp":"Q2","accn":"original"}
        revised=dict(fact,val=120,filed="2024-09-01",accn="revised",form="10-Q/A")
        future=dict(fact,val=130,filed="2025-01-01")
        payload={"cik":1,"facts":{"us-gaap":{"NetIncomeLoss":{"units":{"USD":[fact,revised,future]}}}}}
        r=extract_facts(payload,"fixture","2024-01-01","2024-12-31")
        self.assertEqual([f["value"] for f in r["facts"]],[100,120])
        self.assertEqual(r["facts"][0]["start"],"2024-01-01")
        self.assertEqual(r["facts"][0]["unit"],"USD")
        self.assertEqual(r["normalization_status"],"raw_facts_only")

if __name__=="__main__":
    unittest.main()
