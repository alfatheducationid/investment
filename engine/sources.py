"""Conservative source acquisition. No credentials or source payloads in logs."""
import csv, io, json, os, time, threading
from datetime import datetime, timezone
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

def utc_now():
    return datetime.now(timezone.utc).isoformat()

_yahoo_lock=threading.Lock()
_yahoo_next=0.0

def yahoo_pace(interval=1.0):
    global _yahoo_next
    with _yahoo_lock:
        delay=max(0,_yahoo_next-time.monotonic())
        if delay:time.sleep(delay)
        _yahoo_next=time.monotonic()+max(1.0,interval)

def yahoo_cooldown(seconds):
    global _yahoo_next
    with _yahoo_lock:_yahoo_next=max(_yahoo_next,time.monotonic()+seconds)

def fetch(url, agent, *, json_body=True, interval=0.25):
    yahoo=url.startswith("https://query1.finance.yahoo.com/")
    for attempt in range(4):
        if yahoo:yahoo_pace(interval)
        else:time.sleep(interval)
        try:
            with urlopen(Request(url,headers={"User-Agent":agent,"Accept":"application/json" if json_body else "text/plain"}),timeout=45) as res:
                return json.load(res) if json_body else res.read().decode("utf-8-sig")
        except HTTPError as exc:
            if yahoo and exc.code==429:
                retry=exc.headers.get("Retry-After","")
                yahoo_cooldown(min(120,max(30,int(retry))) if retry.isdigit() else 30)
            if exc.code not in (429,500,502,503,504) or attempt==3:
                raise RuntimeError(f"source HTTP {exc.code}") from None
            retry=exc.headers.get("Retry-After","")
            delay=max(2**(attempt+1),int(retry)) if retry.isdigit() else 2**(attempt+1)
            if delay>120:
                raise RuntimeError("source requested extended cooldown") from None
            time.sleep(delay)
        except (URLError,TimeoutError):
            if attempt==3:
                raise RuntimeError("source connection failed") from None
            time.sleep(2**(attempt+1))

def parse_directory(text, nasdaq):
    symbol="Symbol" if nasdaq else "ACT Symbol"
    reader=csv.DictReader(io.StringIO(text),delimiter="|")
    required={symbol,"Security Name","Test Issue","ETF"}
    if not required.issubset(reader.fieldnames or []):
        raise ValueError("unexpected symbol directory schema")
    rows=[]
    for row in reader:
        ticker=(row.get(symbol) or "").strip()
        if not ticker or ticker.startswith("File Creation Time") or row.get("Test Issue")!="N":
            continue
        exchange="NASDAQ" if nasdaq else {"N":"NYSE","A":"NYSE American"}.get(row.get("Exchange"))
        if not exchange:
            continue
        name=row.get("Security Name") or ""
        # ETF flag is authoritative for ETFs only. Other types require review.
        rows.append(dict(ticker=ticker,company_name=name,exchange=exchange,
                         asset_type="etf" if row.get("ETF")=="Y" else "unclassified",
                         listing_status="active",source_flag_etf=row.get("ETF")))
    return rows

def listings():
    base="https://www.nasdaqtrader.com/dynamic/SymDir/"
    rows=[]
    for name,flag in (("nasdaqlisted.txt",True),("otherlisted.txt",False)):
        url=base+name
        data=parse_directory(fetch(url,"Investment research",json_body=False),flag)
        if not data:
            raise RuntimeError("empty listing response; do not infer delistings")
        rows.extend(dict(r,source=url,fetched_at=utc_now()) for r in data)
    return rows

def sec_agent():
    agent=os.environ.get("SEC_USER_AGENT","")
    if "@" not in agent:
        raise ValueError("SEC_USER_AGENT must include operator contact email")
    return agent

def sec_facts(cik):
    if not str(cik).isdigit() or not 0<int(cik)<10**10:
        raise ValueError("invalid CIK")
    url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"
    payload=fetch(url,sec_agent())
    if int(payload.get("cik",-1))!=int(cik):
        raise ValueError("SEC issuer mismatch")
    return payload,url

def sec_tickers():
    url="https://www.sec.gov/files/company_tickers_exchange.json"
    data=fetch(url,sec_agent())
    return [dict(zip(data["fields"],row)) for row in data["data"]]

def yahoo_chart(ticker,years=10):
    if not 1<=years<=10:
        raise ValueError("years must be 1-10")
    url="https://query1.finance.yahoo.com/v8/finance/chart/"+quote(ticker,safe="")+"?"+urlencode(dict(range="max" if years==10 else f"{years}y",interval="1d",events="div,splits"))
    # Unofficial endpoint: may refuse automated access. Never bypass a block.
    payload=fetch(url,"Investment research",interval=1.0)
    return payload,url
