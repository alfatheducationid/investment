# Data collection pilot

Manual commands (Python 3.12; standard library):
- python -m unittest discover -s tests -v
- python -m engine.collector --listings
- python -m engine.collector --ticker AAPL --years 5
- SEC_USER_AGENT="Your organization contact@example.com" python -m engine.collector --cik 320193 --years 10

Use your real contact information locally or via a GitHub secret, not a committed value.
Nasdaq Trader directory records are listing candidates, NOT a verified ordinary-stock universe. ETF flags are retained; other securities remain unclassified. No automatic delistings.
SEC data preserves original tagged facts, units, filing dates, durations, and restatements. No conversion of cumulative cash flow into discrete quarters; issuer-level normalization and IFRS mapping remain pending.
Yahoo chart access is unofficial and may fail (HTTP 401/403/429); obey source restrictions, do not bypass blocks. Provider OHLC and adjusted close are distinct; no second split adjustment. Confirm terms and actual access before production.
The pilot prints aggregate counts and does not write to Supabase. Tests use synthetic fixtures; passing fixtures is not proof of live access.
Sources:
- https://www.nasdaqtrader.com/Trader.aspx?id=symboldirdefs
- https://www.sec.gov/search-filings/edgar-application-programming-interfaces
- https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data

Next gates: live source probes, classification and CIK reconciliation, period/units normalization, storage policy and idempotent persistence, then screening and scheduler.

## Storage policy (8 December 2026)
New market-price persistence is limited to a rolling five-year window, excluding the current session. SEC financial history remains up to ten years. Existing stored records are retained; no deletion or retroactive purge. Read-only diagnostic probes may fetch longer history when required; this is not storage authorization. The Master KB is unchanged in this implementation.
