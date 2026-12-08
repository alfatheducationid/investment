import unittest
from datetime import date
from engine.history_policy import MARKET_HISTORY_YEARS, FINANCIAL_HISTORY_YEARS, market_window, years_before
class HistoryPolicyTests(unittest.TestCase):
    def test_windows(self):
        self.assertEqual(MARKET_HISTORY_YEARS,5)
        self.assertEqual(FINANCIAL_HISTORY_YEARS,10)
        rows=[dict(price_date=d) for d in ("2021-12-07","2021-12-08","2026-12-07","2026-12-08")]
        self.assertEqual(market_window(rows,date(2026,12,8)),rows[1:3])
    def test_leap(self):
        self.assertEqual(years_before(date(2024,2,29),5),date(2019,2,28))
