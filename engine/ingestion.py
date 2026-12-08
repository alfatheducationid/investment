"""Additive, idempotent source persistence. Never updates/deletes old rows."""
import argparse,base64,gzip,hashlib,json,os,re,time
from collections import defaultdict
from datetime import date,datetime,timedelta
from zoneinfo import ZoneInfo
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from urllib.parse import urlencode,quote
from .sources import fetch,sec_facts
from .market import normalize_chart
from .financial import extract_facts
from .history_policy import MARKET_HISTORY_YEARS, FINANCIAL_HISTORY_YEARS, years_before, market_window

URL="https://thmeewgzybmjwtsoimbp.supabase.co"
ALLOWED={"stocks","market_data","market_history_archive","ingestion_raw_batches"}
class Store:
    def __init__(self):
        url=(os.getenv("SUPABASE_URL") or URL).rstrip("/")
        if url!=URL:
            raise ValueError("unexpected project URL")
        key=os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        if not key: raise ValueError("missing credential")
        self.headers={"apikey":key,"Accept":"application/json"}
        if not key.startswith("sb_secret_"): self.headers["Authorization"]="Bearer "+key
    def request(self,table,params,rows=None):
        if table not in ALLOWED or (rows is not None and table not in {"market_data","ingestion_raw_batches"}):
            raise ValueError("table outside ingestion scope")
        h=dict(self.headers)
        body=None
        if rows is not None:
            h.update({"Content-Type":"application/json","Prefer":"resolution=ignore-duplicates,return=representation,missing=default"})
            body=json.dumps(rows,allow_nan=False,separators=(",",":")).encode()
        req=Request(URL+"/rest/v1/"+table+"?"+urlencode(params),data=body,headers=h)
        for attempt in range(3):
            try:
                with urlopen(req,timeout=60) as r: return json.load(r)
            except HTTPError as e:
                if e.code not in (429,500,502,503,504) or attempt==2: raise RuntimeError(f"{table}: HTTP {e.code}") from None
            except (URLError,TimeoutError):
                if attempt==2: raise RuntimeError(f"{table}: network failure") from None
            time.sleep(2**attempt)
    def insert(self,table,rows,conflict,select):
        return self.request(table,{"on_conflict":conflict,"select":select},rows) if rows else []

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()

def pack(stock_id,kind,rows,source,date_key):
    groups=defaultdict(list)
    for row in rows:
        clean={k:v for k,v in row.items() if k!="fetched_at"}
        groups[int(clean[date_key][:4])].append(clean)
    result=[]
    for year,items in sorted(groups.items()):
        # Stable ordering and exact duplicate removal; revisions with distinct facts remain.
        encoded=sorted(set(canonical(x) for x in items))
        items=[json.loads(x) for x in encoded]
        raw=canonical(items)
        dates=sorted(x[date_key] for x in items)
        result.append(dict(stock_id=stock_id,source_kind=kind,period_year=year,
             payload_sha256=hashlib.sha256(raw).hexdigest(),record_count=len(items),
             first_date=dates[0],last_date=dates[-1],source_url=source,
             payload=base64.b64encode(gzip.compress(raw,mtime=0)).decode()))
    return result

def confirm_payload(store,batch):
    params={k:"eq."+str(batch[k]) for k in ("stock_id","source_kind","period_year","payload_sha256")}
    params["select"]="payload,payload_sha256,record_count"
    rows=store.request("ingestion_raw_batches",params)
    if len(rows)!=1: raise RuntimeError("missing or duplicate persisted payload")
    raw=gzip.decompress(base64.b64decode(rows[0]["payload"]))
    if hashlib.sha256(raw).hexdigest()!=batch["payload_sha256"] or len(json.loads(raw))!=batch["record_count"]:
        raise RuntimeError("read-back integrity failed")

def collect(ticker,store):
    stocks=store.request("stocks",{"select":"id,ticker,cik,currency,asset_type,listing_status","ticker":"eq."+ticker,"limit":2})
    if len(stocks)!=1 or stocks[0]["asset_type"]!="stock" or stocks[0]["listing_status"]!="active":
        raise ValueError("ticker not uniquely active stock in existing universe")
    stock=stocks[0]; sid=stock["id"]
    if not stock["cik"]: raise ValueError("missing CIK")
    today=datetime.now(ZoneInfo("America/New_York")).date()
    earliest=years_before(today,MARKET_HISTORY_YEARS)
    financial_start=years_before(today,FINANCIAL_HISTORY_YEARS)
    url="https://query1.finance.yahoo.com/v8/finance/chart/"+quote(ticker,safe="")+f"?range={MARKET_HISTORY_YEARS}y&interval=1d&events=div%2Csplits"
    report=normalize_chart(fetch(url,"Investment research",interval=1.0),ticker,url,earliest.isoformat())
    if report["currency"]!=stock["currency"]: raise ValueError("currency mismatch")
    # Exclude today's potentially unfinished session. Provider adjustments retained.
    market=market_window(report["rows"],today)
    if not market or report["gap_dates"]: raise ValueError("market data incomplete")
    if ticker=="AAPL" and (len(market)<1150 or date.fromisoformat(market[0]["price_date"])>earliest+timedelta(days=14) or date.fromisoformat(market[-1]["price_date"])<today-timedelta(days=7)):
        raise ValueError("AAPL historical coverage gate failed")
    payload,sec_url=sec_facts(stock["cik"])
    fin=extract_facts(payload,sec_url,financial_start.isoformat(),today.isoformat())
    facts=fin["facts"]
    if not facts: raise ValueError("empty SEC facts")
    if ticker=="AAPL" and not {"NetIncomeLoss","Assets"}.issubset({f["tag"] for f in facts}): raise ValueError("missing SEC core tags")
    batches=pack(sid,"yahoo_daily",market,url,"price_date")+pack(sid,"sec_facts",facts,sec_url,"end")
    archive=store.request("market_history_archive",{"select":"last_date","stock_id":"eq."+str(sid),"limit":1})
    # Only materialize dates beyond historical archive; old daily rows ignored on conflict.
    daily=[dict(r,stock_id=sid) for r in market if not archive or r["price_date"]>archive[0]["last_date"]]
    if not archive: daily=daily[-10:] # daily table is recent cache; full source retained in batches
    return batches,daily

def persist(store,batches,daily):
    inserted=store.insert("ingestion_raw_batches",batches,"stock_id,source_kind,period_year,payload_sha256","stock_id,source_kind,period_year,payload_sha256")
    for batch in batches: confirm_payload(store,batch)
    added=store.insert("market_data",daily,"stock_id,price_date","stock_id,price_date")
    for row in daily:
        found=store.request("market_data",{"select":"stock_id,price_date","stock_id":"eq."+str(row["stock_id"]),"price_date":"eq."+row["price_date"]})
        if len(found)!=1: raise RuntimeError("daily read-back missing or duplicate")
    return len(inserted),len(added)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--ticker",required=True,help="one existing ticker per pilot invocation")
    p.add_argument("--commit",action="store_true")
    a=p.parse_args()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9.\\-]{0,14}',a.ticker): p.error('invalid ticker')
    store=Store(); batches,daily=collect(a.ticker,store)
    size=sum(len(b["payload"]) for b in batches)
    if size>2_000_000: raise RuntimeError("pilot payload exceeds safety limit")
    print(json.dumps(dict(ticker=a.ticker,market_bars=sum(b["record_count"] for b in batches if b["source_kind"]=="yahoo_daily"),sec_facts=sum(b["record_count"] for b in batches if b["source_kind"]=="sec_facts"),batches=len(batches),encoded_bytes=size,daily_candidates=len(daily),commit=a.commit)))
    if not a.commit: return
    first=persist(store,batches,daily)
    second=persist(store,batches,daily)
    print(json.dumps(dict(first_raw_inserted=first[0],first_daily_inserted=first[1],replay_raw_inserted=second[0],replay_daily_inserted=second[1],verified_batches=len(batches),verified_daily_keys=len(daily))))
    if second!=(0,0): raise RuntimeError("idempotency replay failed")
    print("PASS: read-back integrity and zero-insert identical replay")

if __name__=="__main__": main()
