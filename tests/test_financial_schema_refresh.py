import unittest
from unittest.mock import patch
from datetime import date
from engine import pipeline
from engine.financial import FACT_SCHEMA_VERSION,TAGS
class Refresh(unittest.TestCase):
    def test_new_schema_requires_pull_even_same_filings(self):
        class Mem:
            def __init__(self):self.data={"financial/1":[{"end":"2025-12-31"}],"filings/1":["old"]}
            def get(self,k,default=None):return self.data.get(k,default)
            def put(self,k,v):self.data[k]=v
            def financial_schema_version(self,sid):return "legacy"
        s=Mem()
        with patch("engine.pipeline.submissions",return_value={"filings":{"recent":{"accessionNumber":["old"],"form":["10-K"]}}}),patch("engine.pipeline.sec_facts",side_effect=ValueError("refresh invoked")) as fetch:
            with self.assertRaisesRegex(ValueError,"refresh invoked"):pipeline.financial(s,{"id":"1","cik":1},date(2026,12,10))
            fetch.assert_called_once()
        self.assertIn("CommonStockDividendsPerShareDeclared",TAGS)
        self.assertIn("DebtCurrent",TAGS)
