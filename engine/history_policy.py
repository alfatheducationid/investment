"""Market storage window is separate from SEC financial history."""
from datetime import date

MARKET_HISTORY_YEARS = 5
FINANCIAL_HISTORY_YEARS = 10

def years_before(day, years):
    try:
        return day.replace(year=day.year-years)
    except ValueError:
        return day.replace(year=day.year-years, day=28)

def market_window(rows, today):
    start=years_before(today, MARKET_HISTORY_YEARS).isoformat()
    return [r for r in rows if start <= r["price_date"] < today.isoformat()]
