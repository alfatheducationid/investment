import unittest
from engine.universe import explicit_class,reconcile
def listing(ticker,name,exchange="NASDAQ",etf="N"):
    return dict(ticker=ticker,company_name=name,exchange=exchange,etf_flag=etf,source="fixture")
class UniverseTests(unittest.TestCase):
    def test_etf(self):
        self.assertEqual(explicit_class("Common Stock","Y")[0],"etf")
    def test_preferred(self):
        self.assertEqual(explicit_class("Issuer Preferred Stock","N")[0],"preferred")
    def test_identity_and_absence(self):
        old=[dict(id=1,ticker="ABC",company_name="ABC Common Stock",exchange="NASDAQ",asset_type="stock",cik="1",metadata=dict(eligible_for_screening=True,security_class="common_equity")),dict(id=2,ticker="OLD",company_name="Old",exchange="NYSE",asset_type="stock",cik="2",metadata={})]
        sec=[dict(ticker="ABC",cik=1,exchange="Nasdaq"),dict(ticker="NEW",cik=3,exchange="Nasdaq")]
        rows=reconcile([listing("ABC","ABC Common Stock"),listing("NEW","New Common Stock")],sec,old)
        self.assertEqual(rows[0]["state"],"eligible_existing")
        self.assertEqual(rows[1]["state"],"operating_status_review")
        self.assertEqual(rows[2]["state"],"possible_delisting_or_symbol_change")
        self.assertTrue(rows[1]["new_candidate"])
    def test_reused_ticker(self):
        old=[dict(id=1,ticker="ABC",company_name="Old",exchange="NASDAQ",asset_type="stock",cik="1",metadata=dict(eligible_for_screening=True))]
        rows=reconcile([listing("ABC","New Common Stock")],[dict(ticker="ABC",cik=2,exchange="Nasdaq")],old)
        self.assertEqual(rows[0]["state"],"identity_review")
