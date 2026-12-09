import unittest
from datetime import date
from engine.auto_valuation import aligned_dates,annual,build,MACRO
from engine.analytics import value_model
from engine.smoke import facts
from unittest.mock import patch
DAY=date(2026,12,9)
class AutoValuation(unittest.TestCase):
    def setUp(self):
        self.stock={"classification":"common_equity","currency":"USD","issuer_evidence":{"recent_forms":["10-K"],"sec_exchanges":["NYSE"]}}
        self.market=[{"price_date":"2026-12-08","close":20,"adjusted_close":20}]
        self.rows=[]
        for y in (2022,2023,2024,2025):
            d=f"{y}-12-31";start=f"{y}-01-01";i=y-2021
            for t,val,instant,unit in [("Revenues",1000+100*i,False,"USD"),("NetIncomeLoss",100+10*i,False,"USD"),("StockholdersEquity",500+20*i,True,"USD"),("WeightedAverageNumberOfDilutedSharesOutstanding",100,False,"shares"),("NetCashProvidedByUsedInOperatingActivities",200+20*i,False,"USD"),("PaymentsToAcquirePropertyPlantAndEquipment",50,False,"USD"),("InterestExpense",10,False,"USD"),("IncomeTaxExpenseBenefit",30,False,"USD"),("LongTermDebt",100,True,"USD"),("ShortTermBorrowings",20,True,"USD"),("CashAndCashEquivalentsAtCarryingValue",30,True,"USD")]:
                self.rows.append(dict(taxonomy="us-gaap",tag=t,unit=unit,value=val,start=None if instant else start,end=d,filed=f"{y+1}-02-01",form="10-K",accession=str(y),source="fixture"))
    @patch("engine.auto_valuation.rates",return_value=(.1,1.0,48))
    def test_methods(self,_):
        for p,method in (("general","FCFF"),("growth","FCFF"),("bank","residual_income"),("insurance","residual_income"),("cyclical","normalized_earnings")):
            m=build(self.stock,p,self.rows,self.market,[],DAY)
            self.assertEqual(m["method"],method)
            self.assertFalse(m["decision_ready"])
            v=value_model(m)
            self.assertLessEqual(v["bear"],v["base"])
            self.assertLessEqual(v["base"],v["bull"])
            self.assertTrue(m["financial_evidence"])
    @patch("engine.auto_valuation.rates",return_value=(.1,1.0,48))
    def test_missing_and_share_guard(self,_):
        with self.assertRaisesRegex(ValueError,"debt"):
            build(self.stock,"general",[r for r in self.rows if r["tag"]!="ShortTermBorrowings"],self.market,[],DAY)
        with self.assertRaisesRegex(ValueError,"share/ADS"):
            build(self.stock,"general",self.rows,self.market,[],DAY,issuer_listings=2)
        with self.assertRaisesRegex(ValueError,"AFFO"):
            build(self.stock,"reit",self.rows,self.market,[],DAY)
