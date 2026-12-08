import unittest
from datetime import date
from engine.incremental import delta,active_rows,object_for
class IncrementalTests(unittest.TestCase):
    def test_market_delta(self):
        a=dict(price_date="2026-12-04",close=10,source="first")
        b=dict(price_date="2026-12-07",close=11)
        self.assertEqual(delta("yahoo_daily",[dict(a,source="other"),b],[a]),[b])
        self.assertEqual(delta("yahoo_daily",[a,b],[a,b]),[])
    def test_revision_revert(self):
        a=dict(price_date="2026-12-04",close=10)
        b=dict(a,close=12)
        rev=delta("yahoo_daily",[b],[a])
        revert=delta("yahoo_daily",[a],[a]+rev)
        self.assertEqual(len(rev),1)
        self.assertEqual(len(revert),1)
        self.assertNotEqual(object_for(1,"yahoo_daily",[a],"x")[0]["payload_sha256"],object_for(1,"yahoo_daily",revert,"x")[0]["payload_sha256"])
        self.assertEqual(delta("yahoo_daily",[a],[a]+rev+revert),[])
    def test_sec_amendment(self):
        a=dict(taxonomy="us-gaap",tag="Assets",unit="USD",end="2025-12-31",filed="2026-02-01",accession="a",value=100)
        b=dict(a,accession="b",filed="2026-03-01",value=110)
        self.assertEqual(delta("sec_facts",[a,b],[a]),[b])
    def test_rolling(self):
        rows=[dict(price_date=d) for d in ("2021-12-07","2021-12-08","2026-12-07","2026-12-08")]
        self.assertEqual(active_rows("yahoo_daily",rows,date(2026,12,8)),rows[1:3])
