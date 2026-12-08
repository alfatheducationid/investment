"""Full listing reconciliation, preserving existing stock identities and history."""
import argparse,csv,hashlib,io,json,os,re,sys
from collections import Counter,defaultdict
from datetime import datetime,timezone,timedelta
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from .sources import fetch,sec_tickers
from .ingestion import canonical,URL

TARGET={"NASDAQ","NYSE","NYSE American"}
BASE="https://www.nasdaqtrader.com/dynamic/SymDir/"
SEC_URL="https://www.sec.gov/files/company_tickers_exchange.json"
EXCHANGE={"N":"NYSE","A":"NYSE American","P":"NYSE Arca","Z":"Cboe BZX","V":"IEX","M":"NYSE Chicago","J":"Cboe EDGA","K":"Cboe EDGX"}
def exname(s):
    s=str(s or "").strip().lower()
    return {"nasdaq":"NASDAQ","nyse":"NYSE","nyse american":"NYSE American","nyse mkt":"NYSE American","amex":"NYSE American","nysearca":"NYSE Arca","nyse arca":"NYSE Arca"}.get(s,s)
def alias(s):
    return str(s).upper().replace("-",".")
def cik(s):
    return str(int(s)) if str(s or "").isdigit() else None

def directory(text,nasdaq):
    source=BASE+("nasdaqlisted.txt" if nasdaq else "otherlisted.txt")
    symbol="Symbol" if nasdaq else "ACT Symbol"
    reader=csv.DictReader(io.StringIO(text),delimiter="|")
    required={symbol,"Security Name","Test Issue","ETF"}
    if not nasdaq: required.add("Exchange")
    if not required.issubset(reader.fieldnames or []): raise ValueError("directory schema changed")
    rows=[]; footer=None; tests=0
    for row in reader:
        ticker=(row.get(symbol) or "").strip()
        if ticker.startswith("File Creation Time:"):
            footer=ticker.split(":",1)[1].strip();continue
        if row.get("Test Issue")=="Y":
            tests+=1;continue
        if not ticker or row.get("Test Issue")!="N": raise ValueError("malformed directory row")
        exchange="NASDAQ" if nasdaq else EXCHANGE.get(row.get("Exchange"),"OTHER:"+str(row.get("Exchange")))
        rows.append(dict(ticker=ticker,company_name=row.get("Security Name") or "",exchange=exchange,
                         etf_flag=row.get("ETF"),source=source))
    if not footer or not rows: raise ValueError("missing listing footer or empty file")
    m=re.fullmatch(r"(\d{2})(\d{2})(\d{4})(?:\d{2}:\d{2})?",footer)
    if not m: raise ValueError("unrecognized directory creation time")
    day=datetime.strptime("".join(m.groups()),"%m%d%Y").date()
    age=(datetime.now(timezone.utc).date()-day).days
    if age< -1 or age>7: raise ValueError("directory source stale or future-dated")
    return rows,footer,tests

def explicit_class(name,etf):
    n=name.lower()
    if etf=="Y": return "etf","official ETF flag"
    if re.search(r"\b(?:warrants?|wts)\b",n): return "warrant","security name"
    if re.search(r"\b(?:rights?|subscription rights)\b(?:\s|$|,)",n) and not re.search(r"\b(?:human rights|rights management)\b",n): return "rights","security name; review if issuer name"
    if re.search(r"\b(?:preferred|preference shares|depositary shares.*preferred)\b",n): return "preferred","security name"
    if re.search(r"\b(?:senior notes?|subordinated notes?|debentures?|bonds? due|notes? due|debt securities)\b",n): return "debt","security name"
    if re.search(r"\b(?:exchange.traded notes?|etn)\b",n): return "etn","security name"
    if re.search(r"\b(?:units? consisting|units? each|units? representing|units?$)\b",n): return "unit","security name"
    if re.search(r"\b(?:closed.end fund|income fund|municipal fund|bond fund|investment fund)\b",n): return "fund","security name"
    if re.search(r"\b(?:acquisition corp(?:oration)?|blank check|special purpose acquisition)\b",n): return "spac_candidate","security name; verify business status"
    if re.search(r"\b(?:american depositary|american depository|ads each|adr)\b",n): return "adr_equity","security name"
    if re.search(r"\b(?:common stock|common shares|ordinary shares|ordinary stock|common equity)\b",n): return "common_equity","security name"
    return "unclassified","insufficient explicit security-type evidence"

def index(rows,key):
    out=defaultdict(list)
    for r in rows: out[key(r)].append(r)
    return out

def match(row,exact,aliases,exchange_key="exchange"):
    t=row["ticker"].upper(); ex=row["exchange"]
    candidates=exact.get(t,[])
    exact_exchange=[x for x in candidates if exname(x.get(exchange_key))==ex]
    if len(exact_exchange)==1:return exact_exchange[0],"exact_ticker_exchange"
    if len(candidates)==1:return candidates[0],"exact_ticker_exchange_unconfirmed"
    if candidates:return None,"ambiguous_exact"
    candidates=aliases.get(alias(t),[])
    same=[x for x in candidates if exname(x.get(exchange_key))==ex]
    if len(candidates)==1 and len(same)==1:return same[0],"unique_punctuation_alias"
    return None,"ambiguous_alias" if candidates else "not_found"

def reconcile(listings,sec,old):
    old_exact=index(old,lambda x:x["ticker"].upper())
    old_alias=index(old,lambda x:alias(x["ticker"]))
    sec_exact=index(sec,lambda x:x["ticker"].upper())
    sec_alias=index(sec,lambda x:alias(x["ticker"]))
    live_exact=index(listings,lambda x:x["ticker"].upper())
    matched=set(); rows=[]
    for row in sorted(listings,key=lambda r:(r["exchange"],r["ticker"])):
        previous,om=match(row,old_exact,old_alias)
        sr,sm=match(row,sec_exact,sec_alias)
        prior_cik=cik(previous.get("cik")) if previous else None
        sec_cik=cik(sr.get("cik")) if sr else None
        mismatch=bool(prior_cik and sec_cik and prior_cik!=sec_cik)
        if previous: matched.add(previous["id"])
        cls,evidence=explicit_class(row["company_name"],row["etf_flag"])
        meta=(previous.get("metadata") or {}) if previous else {}
        eligible_prior=meta.get("eligible_for_screening") is True and previous and previous["asset_type"]=="stock"
        old_class=meta.get("security_class")
        target=row["exchange"] in TARGET
        name_same=bool(previous and re.sub(r"[^a-z0-9]","",str(previous.get("company_name","")).lower())==re.sub(r"[^a-z0-9]","",row["company_name"].lower()))
        identity_ok=bool(previous and not mismatch and (prior_cik and sec_cik and prior_cik==sec_cik or name_same))
        sec_exchange_ok=sm in {"exact_ticker_exchange","unique_punctuation_alias"}
        if not target:
            state="out_of_scope_exchange"
        elif len(live_exact[row["ticker"].upper()])>1 or mismatch or om.startswith("ambiguous") or sm.startswith("ambiguous"):
            state="identity_review"
        elif cls in {"etf","warrant","rights","preferred","debt","etn","unit","fund"}:
            state="excluded"
            if eligible_prior: state="classification_conflict"
        elif cls=="spac_candidate":
            state="operating_status_review"
        elif eligible_prior and identity_ok and om in {"exact_ticker_exchange","unique_punctuation_alias"}:
            cls=old_class or cls; evidence="existing verified classification + current identity; provisional"
            state="eligible_existing"
        elif previous and previous["asset_type"] not in ("stock","etf") and identity_ok and cls=="unclassified":
            cls=previous["asset_type"];evidence="existing classification; provisional"
            state="excluded_existing"
        elif cls in {"common_equity","adr_equity"} and sec_cik and sec_exchange_ok:
            state="operating_status_review"
        else:
            state="unresolved_classification"
        rows.append(dict(**row,kind="listing",classification=cls,evidence=evidence,state=state,
                         existing_id=previous["id"] if previous else None,existing_ticker=previous["ticker"] if previous else None,
                         existing_asset_type=previous["asset_type"] if previous else None,existing_match=om,
                         prior_cik=prior_cik,sec_cik=sec_cik,sec_match=sm,sec_name=sr.get("name") if sr else None,
                         new_candidate=not previous and not om.startswith("ambiguous"),identity_changed=mismatch,
                         exchange_changed=bool(previous and previous.get("exchange") and exname(previous["exchange"])!=row["exchange"])))
    for prev in sorted(old,key=lambda x:x["id"]):
        if prev["id"] in matched:continue
        # Do not label delisted based on absence; old ETFs may be outside source scope.
        sr,sm=match(dict(ticker=prev["ticker"],exchange=exname(prev.get("exchange"))),sec_exact,sec_alias)
        rows.append(dict(kind="existing_only",ticker=prev["ticker"],company_name=prev["company_name"],
                         exchange=prev.get("exchange"),existing_id=prev["id"],existing_asset_type=prev["asset_type"],
                         state="possible_delisting_or_symbol_change" if exname(prev.get("exchange")) in TARGET else "existing_outside_scope",
                         prior_cik=cik(prev.get("cik")),sec_cik=cik(sr.get("cik")) if sr else None,sec_match=sm,
                         classification=(prev.get("metadata") or {}).get("security_class") or prev["asset_type"],
                         evidence="absent from current directory; independent delisting confirmation required"))
    if len(matched)+sum(r["kind"]=="existing_only" for r in rows)!=len(old):raise RuntimeError("existing coverage mismatch")
    return rows

class SnapshotStore:
    def __init__(self):
        if (os.getenv("SUPABASE_URL") or URL).rstrip("/")!=URL:raise ValueError("unexpected project URL")
        key=os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        if not key:raise ValueError("missing credential")
        self.headers={"apikey":key,"Accept":"application/json"}
        if not key.startswith("sb_secret_"):self.headers["Authorization"]="Bearer "+key
    def request(self,table,params,body=None):
        if table not in {"stocks","universe_refresh_snapshots"} or body is not None and table!="universe_refresh_snapshots":raise ValueError("scope violation")
        h=dict(self.headers);data=None
        if body is not None:
            h.update({"Content-Type":"application/json","Prefer":"resolution=ignore-duplicates,return=representation"})
            data=canonical(body)
        req=Request(URL+"/rest/v1/"+table+"?"+urlencode(params),headers=h,data=data)
        try:
            with urlopen(req,timeout=90) as r:return json.load(r)
        except HTTPError as e:raise RuntimeError(f"{table}: HTTP {e.code}") from None
    def stocks(self):
        rows=[];last=0
        while True:
            page=self.request("stocks",dict(select="id,ticker,company_name,cik,exchange,asset_type,listing_status,metadata",id="gt."+str(last),order="id.asc",limit=500))
            if not page:break
            rows.extend(page);last=page[-1]["id"]
        if len(rows)<1000:raise RuntimeError("unexpectedly small existing universe")
        return rows
    def save(self,rows,summary):
        snapshot=hashlib.sha256(canonical([rows,summary])).hexdigest()
        records=[]
        for n,i in enumerate(range(0,len(rows),250),1):
            chunk=rows[i:i+250]
            records.append(dict(snapshot_sha256=snapshot,chunk_no=n,chunk_sha256=hashlib.sha256(canonical(chunk)).hexdigest(),record_count=len(chunk),records=chunk,summary=None))
        inserted=0
        for batch in records:
            inserted+=len(self.request("universe_refresh_snapshots",dict(on_conflict="snapshot_sha256,chunk_no",select="chunk_no"),[batch]))
        for b in records:
            found=self.request("universe_refresh_snapshots",dict(snapshot_sha256="eq."+snapshot,chunk_no="eq."+str(b["chunk_no"]),select="records,chunk_sha256,record_count"))
            if len(found)!=1 or found[0]["record_count"]!=b["record_count"] or hashlib.sha256(canonical(found[0]["records"])).hexdigest()!=b["chunk_sha256"]:raise RuntimeError("snapshot integrity failure")
        manifest=dict(snapshot_sha256=snapshot,chunk_no=0,chunk_sha256=hashlib.sha256(canonical([])).hexdigest(),record_count=0,records=[],summary=summary)
        inserted+=len(self.request("universe_refresh_snapshots",dict(on_conflict="snapshot_sha256,chunk_no",select="chunk_no"),[manifest]))
        replay=self.request("universe_refresh_snapshots",dict(on_conflict="snapshot_sha256,chunk_no",select="chunk_no"),[manifest,records[0]])
        if replay:raise RuntimeError("snapshot replay inserted duplicate")
        print(json.dumps(dict(snapshot=snapshot,chunks=len(records),inserted=inserted,verified_records=len(rows),replay_inserted=len(replay))))
        return snapshot

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--commit",action="store_true")
    a=p.parse_args()
    listings=[];sources=[];tests=0
    for fn,nasdaq in (("nasdaqlisted.txt",True),("otherlisted.txt",False)):
        rows,footer,nt=directory(fetch(BASE+fn,"Investment research",json_body=False),nasdaq)
        listings.extend(rows);tests+=nt;sources.append(dict(url=BASE+fn,creation=footer,records=len(rows)))
    if len(listings)<7000:raise RuntimeError("directory unexpectedly small; no absence inference")
    sec=sec_tickers()
    if len(sec)<5000 or any("ticker" not in x or "cik" not in x or "exchange" not in x for x in sec):raise RuntimeError("SEC crosswalk incomplete")
    store=SnapshotStore();old=store.stocks()
    rows=reconcile(listings,sec,old)
    active=[r for r in rows if r["kind"]=="listing"]
    target=[r for r in active if r["exchange"] in TARGET]
    summary=dict(sources=sources,sec_source=SEC_URL,sec_rows=len(sec),test_issues_excluded=tests,existing_rows=len(old),
                 all_listings=len(active),target_listings=len(target),outside_scope=len(active)-len(target),
                 classification_counts=dict(Counter(r["classification"] for r in target)),
                 state_counts=dict(Counter(r["state"] for r in rows)),
                 new_target=sum(r["new_candidate"] for r in target),new_target_states=dict(Counter(r["state"] for r in target if r["new_candidate"])),
                 target_sec_matches=sum(r["sec_cik"] is not None for r in target),
                 identity_conflicts=sum(r["identity_changed"] for r in target),
                 exchange_changes=sum(r["exchange_changed"] for r in target),
                 confirmed_delistings=0,classification_version="3.0-reconciliation-provisional",
                 master_stocks_modified=False)
    print(json.dumps(summary,sort_keys=True))
    if a.commit:store.save(rows,summary)
if __name__=="__main__":main()
