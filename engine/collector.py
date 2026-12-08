"""Manual collection pilot. Only aggregate counts printed; no DB mutations."""
import argparse,json
from datetime import date
from .sources import listings,sec_facts,yahoo_chart
from .market import normalize_chart
from .financial import extract_facts
from .history_policy import MARKET_HISTORY_YEARS, FINANCIAL_HISTORY_YEARS, years_before

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--listings",action="store_true")
    p.add_argument("--ticker")
    p.add_argument("--cik")
    p.add_argument("--years",type=int,default=None,choices=range(1,11),help="optional read-only probe override; persistence uses five market years")
    args=p.parse_args()
    if not (args.listings or args.ticker or args.cik):
        p.error("select listings, ticker or CIK")
    today=date.today()
    market_years=args.years or MARKET_HISTORY_YEARS
    financial_years=args.years or FINANCIAL_HISTORY_YEARS
    result={"mode":"collection_pilot","persisted":False,"production_ready":False}
    if args.listings:
        rows=listings()
        result["listing_candidates"]=len(rows)
        result["unclassified"]=sum(r["asset_type"]=="unclassified" for r in rows)
    if args.ticker:
        payload,url=yahoo_chart(args.ticker,market_years)
        market=normalize_chart(payload,args.ticker,url,years_before(today,market_years).isoformat())
        result["market"]={k:v for k,v in market.items() if k not in ("rows","gap_dates")}
        result["market"].update(bars=len(market["rows"]),gaps=len(market["gap_dates"]),first=market["rows"][0]["price_date"],last=market["rows"][-1]["price_date"])
    if args.cik:
        payload,url=sec_facts(args.cik)
        fin=extract_facts(payload,url,years_before(today,financial_years).isoformat(),today.isoformat())
        result["financials"]={"raw_facts":len(fin["facts"]),"invalid":fin["invalid_facts"],"normalization_status":fin["normalization_status"]}
    print(json.dumps(result))

if __name__=="__main__":
    main()
