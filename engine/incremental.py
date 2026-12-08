"""Incremental private storage, immutable deltas, rolling analytical windows.
Existing raw objects remain untouched. SEC companyfacts is a full-source endpoint."""
import argparse,gzip,hashlib,json,re
from collections import defaultdict
from datetime import date,datetime,timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlencode,quote
from .ingestion import canonical,collect
from .object_storage import Storage,BUCKET,persist
from .sources import fetch,sec_facts
from .market import normalize_chart
from .financial import extract_facts
from .history_policy import years_before,MARKET_HISTORY_YEARS,FINANCIAL_HISTORY_YEARS

def key(kind,r):
    if kind=="yahoo_daily":return (r["price_date"],)
    return tuple(r.get(k) for k in ("taxonomy","tag","unit","start","end","filed","form","accession","fy","fp","frame"))
def clean(r):return {k:v for k,v in r.items() if k not in {"source","fetched_at","_prior_version"}}
def version(r):return hashlib.sha256(canonical(r)).hexdigest()
def latest_rows(kind,versions):
    result={}
    for r in versions:result[key(kind,r)]=r
    return result
def delta(kind,incoming,known):
    # Revisions use predecessor digest so A->B->A is not mistaken for old A.
    previous=latest_rows(kind,known)
    out=[]
    for r in sorted(incoming,key=canonical):
        k=key(kind,r);old=previous.get(k)
        if old is not None and canonical(clean(old))==canonical(clean(r)):continue
        item={x:y for x,y in r.items() if x not in {"fetched_at","_prior_version"}}
        if old is not None:item["_prior_version"]=version(old)
        out.append(item);previous[k]=item
    return out
def active_rows(kind,rows,today):
    field="price_date" if kind=="yahoo_daily" else "end"
    start=years_before(today,MARKET_HISTORY_YEARS if kind=="yahoo_daily" else FINANCIAL_HISTORY_YEARS).isoformat()
    return [r for r in rows if start<=r[field]<=today.isoformat() and (kind!="yahoo_daily" or r[field]<today.isoformat())]
def read_history(s,sid):
    items=[];offset=0
    while True:
        page=s.rest("raw_storage_manifest?"+urlencode(dict(select="source_kind,payload_sha256,object_path,record_count,compressed_bytes,fetched_at",stock_id="eq."+str(sid),order="fetched_at.asc,object_path.asc",offset=offset,limit=200)))
        items.extend(page)
        if len(page)<200:break
        offset+=len(page)
    history=defaultdict(list)
    for m in items:
        status,blob=s.call("/storage/v1/object/authenticated/"+quote(BUCKET+"/"+m["object_path"],safe="/"))
        if status!=200:raise RuntimeError("manifest object unavailable")
        raw=gzip.decompress(blob);rows=json.loads(raw)
        if len(blob)!=m["compressed_bytes"] or hashlib.sha256(raw).hexdigest()!=m["payload_sha256"] or len(rows)!=m["record_count"]:raise RuntimeError("historical object integrity mismatch")
        history[m["source_kind"]].extend(rows)
    return history
def object_for(sid,kind,rows,source):
    # Preserve deterministic order within a delta, including predecessor chains.
    raw=canonical(rows);digest=hashlib.sha256(raw).hexdigest();blob=gzip.compress(raw,mtime=0)
    field="price_date" if kind=="yahoo_daily" else "end"
    dates=[r[field] for r in rows]
    return dict(stock_id=sid,source_kind=kind,payload_sha256=digest,object_path=f"{sid}/{kind}/{digest}.json.gz",compressed_bytes=len(blob),record_count=len(rows),first_date=min(dates),last_date=max(dates),source_url=source),blob
def market_source(ticker,period,start,today):
    url="https://query1.finance.yahoo.com/v8/finance/chart/"+quote(ticker,safe="")+"?range="+period+"&interval=1d&events=div%2Csplits"
    r=normalize_chart(fetch(url,"Investment research",interval=1.0),ticker,url,start)
    if r["gap_dates"]:raise RuntimeError("invalid daily bars")
    rows=active_rows("yahoo_daily",r["rows"],today)
    if not rows or date.fromisoformat(rows[-1]["price_date"])<today-timedelta(days=7):raise RuntimeError("stale market data")
    return rows,url,r["currency"]
def collect_delta(s,ticker,force_full=False):
    stocks=s.request("stocks",dict(select="id,ticker,cik,currency,asset_type,listing_status,metadata",ticker="eq."+ticker,limit=2))
    if len(stocks)!=1 or stocks[0]["asset_type"]!="stock" or stocks[0]["listing_status"]!="active":raise ValueError("not a unique active stock")
    stock=stocks[0];sid=stock["id"];meta=stock.get("metadata") or {}
    if meta.get("history_continuity")=="review_required":raise ValueError("issuer continuity review required before collecting predecessor-era financials")
    if not stock["cik"]:raise ValueError("missing CIK")
    today=datetime.now(ZoneInfo("America/New_York")).date()
    start=years_before(today,MARKET_HISTORY_YEARS).isoformat()
    hist=read_history(s,sid)
    current=active_rows("yahoo_daily",list(latest_rows("yahoo_daily",hist["yahoo_daily"]).values()),today)
    current.sort(key=lambda r:r["price_date"])
    full=force_full or not current or date.fromisoformat(current[-1]["price_date"])<today-timedelta(days=25)
    # For mature securities use a full reconciliation if first stored date does
    # not reach the rolling boundary. IPOs may need a full pull until a separate IPO-date gate exists.
    if current and date.fromisoformat(current[0]["price_date"])>date.fromisoformat(start)+timedelta(days=14):full=True
    period="5y" if full else "1mo"
    market,url,currency=market_source(ticker,period,start,today)
    if currency!=stock["currency"]:raise RuntimeError("market currency mismatch")
    old=latest_rows("yahoo_daily",hist["yahoo_daily"])
    if not full and any((r.get("dividends",0)!=0 or r.get("split_factor",1)!=1) and (key("yahoo_daily",r) not in old or clean(old[key("yahoo_daily",r)])!=clean(r)) for r in market):
        period="5y";market,url,currency=market_source(ticker,period,start,today)
        if currency!=stock["currency"]:raise RuntimeError("market currency mismatch")
    if ticker in {"AAPL","JPM"} and period=="5y" and (len(market)<1150 or date.fromisoformat(market[0]["price_date"])>date.fromisoformat(start)+timedelta(days=14)):raise RuntimeError("mature-stock history coverage gate failed")
    if period=="1mo" and len(market)<15:raise RuntimeError("monthly history too sparse")
    payload,sec_url=sec_facts(stock["cik"])
    fin=extract_facts(payload,sec_url,years_before(today,FINANCIAL_HISTORY_YEARS).isoformat(),today.isoformat())["facts"]
    if not fin:raise RuntimeError("empty SEC facts")
    # Exact duplicate source facts collapse. Conflicting values for one filing
    # identity are not silently ordered into fictitious restatements.
    unique={}
    for r in fin:
        k=key("sec_facts",r)
        if k in unique and clean(unique[k])!=clean(r):raise RuntimeError("conflicting SEC facts for identical filing key")
        unique[k]=r
    fin=active_rows("sec_facts",list(unique.values()),today)
    return sid,hist,{"yahoo_daily":(market,url),"sec_facts":(fin,sec_url)},period,today
def run(s,ticker,force_full=False):
    sid,hist,incoming,period,today=collect_delta(s,ticker,force_full)
    s.bucket();stats={}
    for kind,(rows,url) in incoming.items():
        changed=delta(kind,rows,hist[kind]);inserted=(0,0)
        if changed:
            m,b=object_for(sid,kind,changed,url);s.capacity(len(b));inserted=persist(s,m,b)
        # Re-read actual persisted objects and compare identical source replay.
        reloaded=read_history(s,sid)[kind]
        replay=delta(kind,rows,reloaded)
        if replay:raise RuntimeError("identical-input delta replay was nonzero")
        active=active_rows(kind,list(latest_rows(kind,reloaded).values()),today)
        stats[kind]=dict(fetched=len(rows),delta_records=len(changed),uploaded=inserted[0],manifest_inserted=inserted[1],replay_delta=len(replay),active_records=len(active),physical_history_retained=True)
    print(json.dumps(dict(ticker=ticker,market_request=period,stats=stats,capacity=s.capacity(),verified=True)),flush=True)
def main():
    p=argparse.ArgumentParser();p.add_argument("--ticker",action="append",required=True);p.add_argument("--full-reconcile",action="store_true");a=p.parse_args()
    s=Storage();s.capacity()
    for t in a.ticker:
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,14}",t):p.error("invalid ticker")
        run(s,t,a.full_reconcile)
if __name__=="__main__":main()
