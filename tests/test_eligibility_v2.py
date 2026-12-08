import unittest
from engine.eligibility_v2 import classify
class Admission(unittest.TestCase):
    def row(self,t="AAP",name="Advance Auto Parts Inc.",ex="NYSE",sm="exact_ticker_exchange",**kw):
        return dict(dict(ticker=t,company_name=name,exchange=ex,kind="listing",sec_cik="123",sec_match=sm,sec_name="ADVANCE AUTO PARTS INC",etf_flag="N"),**kw)
    def test_bare_company_name(self):
        self.assertEqual(classify(self.row(),{"sic":"5531","tickers":["AAP"]})[0],"ELIGIBLE")
    def test_new_ipo_no_annual(self):
        self.assertEqual(classify(self.row("NEW","New Issuer - Class A Ordinary Share",sec_cik=None,sec_match="not_found"))[0],"ELIGIBLE")
    def test_nyse_american(self):
        self.assertEqual(classify(self.row("ACU","Acme United Common Stock","NYSE American","exact_ticker_exchange_unconfirmed"),{"sic":"3420","tickers":["ACU"],"exchanges":["NYSE"]})[0],"ELIGIBLE")
    def test_adr_and_registry(self):
        self.assertEqual(classify(self.row("ASML","ASML Holding NV - New York Registry Shares"))[0],"ELIGIBLE")
        self.assertEqual(classify(self.row("API","Agora Inc. - ADS"))[:2],("ELIGIBLE","adr_equity"))
    def test_excluded(self):
        for name in ("Issuer Preferred Shares","Issuer Warrants","Issuer Senior Notes Due 2030","Income Fund Common Shares"):
            self.assertEqual(classify(self.row(name=name))[0],"EXCLUDED")
        self.assertEqual(classify(self.row(name="Shell Common Stock"),{"sic":"6770","tickers":["AAP"]})[0],"EXCLUDED")
    def test_ambiguous(self):
        self.assertEqual(classify(self.row(sm="ambiguous_exact"))[0],"UNRESOLVED")
        self.assertEqual(classify(self.row(),{"sic":"5531","tickers":["OTHER"]})[0],"UNRESOLVED")
    def test_prior_not_admission(self):
        self.assertEqual(classify(self.row(name="Unknown Instrument",state="eligible_existing",classification="common_equity"))[0],"UNRESOLVED")

    def test_extra_listing_labels(self):
        for name in ("Alphabet Inc. - Class C Capital Stock","Logitech International SA - Registered Shares","Colliers International - Subordinate Voting Shares","Philips NV NY Registry Shares","Travel Leisure Co. Common  Stock"):
            self.assertEqual(classify(self.row(name=name))[0],"ELIGIBLE")
    def test_company_abbreviations(self):
        self.assertEqual(classify(self.row("TSM","Taiwan Semiconductor Manufacturing Company Ltd.",sec_name="TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD"),{"sic":"3674","tickers":["TSM"]})[0],"ELIGIBLE")
    def test_fund_and_bonds(self):
        self.assertEqual(classify(self.row(name="Some Company Common Stock"),{"recent_forms":["N-2"],"tickers":["AAP"]})[0],"EXCLUDED")
        self.assertEqual(classify(self.row(name="Entergy First Mortgage Bonds, 4.875% Series Due 2066"))[0],"EXCLUDED")
        self.assertEqual(classify(self.row(name="Issuer Depositary Shares"))[0],"UNRESOLVED")

    def test_partnership_units(self):
        row=self.row("AB","AllianceBernstein Holding L.P.  Units")
        self.assertEqual(classify(row,{"sic":"6282","tickers":["AB"]})[:2],("ELIGIBLE","partnership_equity"))
        self.assertEqual(classify(self.row("TESTU","Acquisition Corp. Units, each consisting of shares and warrants"))[0],"EXCLUDED")
        self.assertEqual(classify(self.row("TESTP","Example L.P. Preferred Units"))[0],"EXCLUDED")
    def test_preferred_and_depositary_order(self):
        self.assertEqual(classify(self.row("ATH$A","Athene Holding Depositary Shares representing Preference Share"))[:2],("EXCLUDED","preferred"))
        self.assertEqual(classify(self.row("IRS","IRSA Global Depositary Shares (Each representing ten shares of Common Stock)"))[:2],("ELIGIBLE","adr_equity"))
    def test_reit_and_abbreviation(self):
        self.assertEqual(classify(self.row("GOOD","Gladstone Commercial Corporation - Real Estate Investment Trust"),{"sic":"6519","tickers":["GOOD"]})[:2],("ELIGIBLE","reit_equity"))
        self.assertEqual(classify(self.row("NEM","Newmont Corporation",sec_name="NEWMONT Corp /DE/"),{"sic":"1040","tickers":["NEM"]})[0],"ELIGIBLE")
