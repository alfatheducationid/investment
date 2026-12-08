import unittest
from engine.eligibility import decide
def row(name,cls="rights",**kwargs):
    return dict(dict(kind="listing",ticker="ABC",exchange="NYSE",company_name=name,classification=cls,state="classification_conflict",existing_id=1,prior_cik="1",sec_cik="1",etf_flag="N"),**kwargs)
def evidence(sic="3571"):
    return dict(evidence=dict(sec_evidence=[dict(cik="1",sic=sic,tickers=["ABC"],annual_filings=[dict(form="10-K")],entity_type="operating")]))
class EligibilityTest(unittest.TestCase):
    def test_adr_right_to_receive(self):
        self.assertEqual(decide(row("Issuer American Depositary Shares each representing the right to receive one ordinary share"),evidence())[:2],("ELIGIBLE","adr_equity"))
    def test_partnership(self):
        self.assertEqual(decide(row("Issuer LP Common Units Representing Limited Partner Interests","unit"),evidence())[:2],("ELIGIBLE","partnership_equity"))
    def test_warrant_and_preferred(self):
        self.assertEqual(decide(row("Issuer Warrants to purchase American Depositary Shares","warrant"),evidence())[0],"EXCLUDED")
        self.assertEqual(decide(row("Issuer American Depositary Shares representing Preferred Shares","preferred"),evidence())[0],"EXCLUDED")
    def test_fund(self):
        self.assertEqual(decide(row("Example Total Return Fund, Inc. Common Stock","common_equity"),evidence())[0],"EXCLUDED")
    def test_shell(self):
        self.assertEqual(decide(row("Issuer Common Stock","common_equity"),evidence("6770"))[0],"EXCLUDED")
    def test_absence(self):
        self.assertEqual(decide(row("Issuer Common Stock","common_equity",kind="existing_only"),evidence())[0],"UNRESOLVED")
    def test_conflict(self):
        self.assertEqual(decide(row("Issuer Common Stock","common_equity",identity_changed=True),evidence())[0],"UNRESOLVED")
