import unittest
from engine.ingestion import pack,canonical
class TestIngestion(unittest.TestCase):
    def test_stable_hash(self):
        a=dict(price_date="2024-01-02",close=10,fetched_at="first")
        b=dict(price_date="2024-01-03",close=11,fetched_at="first")
        first=pack(1,"yahoo_daily",[a,b],"fixture","price_date")[0]
        replay=pack(1,"yahoo_daily",[dict(b,fetched_at="later"),a,a],"fixture","price_date")[0]
        self.assertEqual(first["payload_sha256"],replay["payload_sha256"])
        self.assertEqual(first["payload"],replay["payload"])
        self.assertEqual(first["record_count"],2)
    def test_revisions_distinct(self):
        a=dict(end="2024-12-31",tag="Assets",value=10,accession="original")
        b=dict(a,value=12,accession="amended")
        self.assertEqual(pack(1,"sec_facts",[a,b],"fixture","end")[0]["record_count"],2)
        self.assertNotEqual(pack(1,"sec_facts",[a],"fixture","end")[0]["payload_sha256"],pack(1,"sec_facts",[b],"fixture","end")[0]["payload_sha256"])
