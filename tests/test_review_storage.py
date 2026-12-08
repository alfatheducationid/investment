import unittest,hashlib,gzip,json
from engine.ingestion import pack
from engine.object_storage import consolidate
from engine.universe_review import decide

class ReviewStorageTests(unittest.TestCase):
    def test_content_identity(self):
        a=dict(price_date="2021-12-08",close=100,fetched_at="first")
        b=dict(price_date="2026-12-07",close=200,fetched_at="later")
        x=list(consolidate(1,pack(1,"yahoo_daily",[a,b],"fixture","price_date")))[0]
        y=list(consolidate(1,pack(1,"yahoo_daily",[b,dict(a,fetched_at="other")],"fixture","price_date")))[0]
        self.assertEqual(x,y)
        self.assertEqual(hashlib.sha256(gzip.decompress(x[1])).hexdigest(),x[0]["payload_sha256"])
        self.assertEqual(len(json.loads(gzip.decompress(x[1]))),2)
    def test_absent_not_delisted(self):
        r=dict(state="possible_delisting_or_symbol_change",classification="common_equity",ticker="ABC")
        self.assertEqual(decide(r,dict(delisting_filings=[dict(form="25")])), "delisting_filing_found_security_review")
    def test_identity_conflict_not_merged(self):
        self.assertEqual(decide(dict(state="identity_review",ticker="ABC"),{}),"identity_conflict_unresolved")
    def test_operating_evidence(self):
        row=dict(state="operating_status_review",classification="common_equity",ticker="ABC")
        e=dict(sic="3571",tickers=["ABC"],annual_filings=[dict(form="10-K")])
        self.assertEqual(decide(row,e),"operating_equity_supported_provisional")
        self.assertEqual(decide(row,dict(e,sic="6770")),"shell_or_spac_review")
