"""Database-independent engine. Local atomic state adapter for development only.
No production scheduling or database writes. One writer per state directory."""
import argparse, hashlib,json,os,re,tempfile,time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from urllib.parse import quote,urlencode
from zoneinfo import ZoneInfo
from .sources import fetch,sec_agent,sec_facts,sec_tickers,yahoo_chart
from .universe import BASE,directory,reconcile,alias
from .eligibility_v2 import classify,VERSION as ELIGIBILITY_VERSION
from .market import normalize_chart
from .financial import extract_facts,FORMS,FACT_SCHEMA_VERSION
from .history_policy import years_before
from .incremental import delta,latest_rows,active_rows
from .news import collect_news
from .analytics import screen,analyze
BATCH=1000
def today():return datetime.now(ZoneInfo("America/New_York")).date()
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()
class State:
    def __init__(self,root):self.root=Path(root)
    def path(self,key):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*",key) or ".." in key.split("/"):raise ValueError("invalid state key")
        return self.root/(key+".json")
    def get(self,key,default=None):
        p=self.path(key)
        return json.loads(p.read_text()) if p.exists() else default
    def put(self,key,val):
        p=self.path(key);p.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w",dir=p.parent,delete=False) as f:
            json.dump(val,f,sort_keys=True,allow_nan=False,separators=(",",":"));f.flush();os.fsync(f.fileno())
        os.replace(f.name,p)
def submissions(cik):
    d=fetch(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json",sec_agent(),interval=.55)
    if int(d.get("cik",-1))!=int(cik):raise ValueError("issuer mismatch")
    return d
def filing_ids(d):
    recent=d.get("filings",{}).get("recent",{})
    return sorted(set(a for a,f in zip(recent.get("accessionNumber",[]),recent.get("form",[])) if f in FORMS))
def universe(s):
    listings=[]
    for name,flag in (("nasdaqlisted.txt",True),("otherlisted.txt",False)):
        listings.extend(directory(fetch(BASE+name,"Investment research",json_body=False),flag)[0])
    old=s.get("universe",[])
    # Stable security identity is a digest of ticker, exchange, CIK, not ticker alone.
    old_by_id={r["id"]:r for r in old if r.get("id")}
    rows=reconcile(listings,sec_tickers(),[r for r in old if r.get("id") and r.get("status")=="ELIGIBLE"])
    evidence={};out=[]
    candidates=sorted({r["sec_cik"] for r in rows if r.get("sec_cik") and r["kind"]=="listing" and classify(r)[0]!="EXCLUDED"})
    def issuer_evidence(cik):
        try:
            d=submissions(cik);recent=d.get("filings",{}).get("recent",{})
            return cik,dict(cik=cik,sic=str(d.get("sic") or ""),tickers=d.get("tickers") or [],exchanges=d.get("exchanges") or [],entity_type=d.get("entityType"),recent_forms=sorted(set(recent.get("form",[]))),annual_filings=[f for f in recent.get("form",[]) if f in {"10-K","20-F","40-F","10-K/A","20-F/A","40-F/A"}])
        except (ValueError,RuntimeError,KeyError,OSError):return cik,{}
    # Three workers with per-request delay, below SEC's published rate limit.
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i,(cik,e) in enumerate(pool.map(issuer_evidence,candidates),1):
            evidence[cik]=e
            if i%500==0:print(json.dumps({"issuer_evidence_checked":i,"total":len(candidates)}),flush=True)
    for r in rows:
        cik=r.get("sec_cik")
        ev=evidence.get(cik,{})
        status,cls,reason=classify(r,ev)
        # Existing IDs preserve continuity only, not eligibility.
        sid=digest([r["ticker"],r.get("exchange"),cik or r.get("prior_cik")])[:24]
        if r.get("existing_id") and r["kind"]=="existing_only":sid=r["existing_id"]
        elif r.get("existing_id") and status=="ELIGIBLE":sid=r["existing_id"]
        row=dict(r,id=sid,status=status,classification=cls,reason=reason,classification_version=ELIGIBILITY_VERSION,financial_coverage="NOT_ASSESSED",issuer_evidence={"sec_checked":bool(ev),"annual_filing_available":bool(ev.get("annual_filings")),"sec_exchanges":ev.get("exchanges",[]),"recent_forms":ev.get("recent_forms",[])},cik=cik or r.get("prior_cik"),asset_type="stock" if status=="ELIGIBLE" else cls,listing_status="active" if r["kind"]=="listing" else "unresolved",currency="USD",sic=(evidence.get(cik) or {}).get("sic"),metadata={"eligible_for_screening":status=="ELIGIBLE","security_class":cls})
        out.append(row)
    if not out:raise RuntimeError("empty universe")
    s.put("universe",out)
    result=dict(total=len(out),statuses=dict(Counter(r["status"] for r in out)),sec_checked=len(candidates),sec_failed=sum(not v for v in evidence.values()),classification_version=ELIGIBILITY_VERSION)
    s.put("jobs/universe-classification",dict(result,status="VERIFIED",cycle=today().isoformat()))
    return result
def ensure_classification(s):
    previous=s.get("jobs/universe-classification",{})
    if previous.get("status")=="VERIFIED" and previous.get("classification_version")==ELIGIBILITY_VERSION:
        return previous
    published=s.get("jobs/universe-publish",{})
    if previous.get("status")!="VERIFIED" or previous.get("classification_version")!="eligibility-v2.1" or published.get("status")!="complete":
        return universe(s)
    rows=s.get("universe",[])
    if len(rows)!=published["count"] or len(rows)!=previous["total"]:raise RuntimeError("snapshot coverage mismatch")
    targets=[r for r in rows if r["status"]=="UNRESOLVED" or (r["status"]=="EXCLUDED" and r.get("reason")=="bundled unit" and re.search(r"\b(?:L\.?\s*P\.?|limited partnership)\b",r.get("company_name",""),re.I))]
    target_ids={r["id"] for r in targets}
    evidence={};fail=[]
    for cik in sorted({r["sec_cik"] for r in targets if r.get("sec_cik")}):
        try:
            d=submissions(cik);forms=d.get("filings",{}).get("recent",{}).get("form",[])
            evidence[cik]=dict(cik=cik,sic=str(d.get("sic") or ""),tickers=d.get("tickers") or [],exchanges=d.get("exchanges") or [],entity_type=d.get("entityType"),recent_forms=sorted(set(forms)),annual_filings=[f for f in forms if f in {"10-K","20-F","40-F","10-K/A","20-F/A","40-F/A"}])
        except (RuntimeError,ValueError,KeyError,OSError):
            fail.append(cik)
    if fail:raise RuntimeError("targeted SEC verification incomplete: "+str(len(fail)))
    changed=[];out=[]
    for r in rows:
        if r["id"] not in target_ids:
            out.append(r);continue
        ev=evidence.get(r.get("sec_cik"),{})
        status,cls,reason=classify(r,ev)
        if status!=r["status"]:changed.append(dict(ticker=r["ticker"],previous=r["status"],status=status,reason=reason))
        out.append(dict(r,status=status,classification=cls,reason=reason,classification_version=ELIGIBILITY_VERSION,asset_type="stock" if status=="ELIGIBLE" else cls,sic=ev.get("sic",r.get("sic")),issuer_evidence={"sec_checked":bool(ev),"annual_filing_available":bool(ev.get("annual_filings")),"sec_exchanges":ev.get("exchanges",[]),"recent_forms":ev.get("recent_forms",[])},metadata={"eligible_for_screening":status=="ELIGIBLE","security_class":cls}))
    if {r["id"] for r in out}!={r["id"] for r in rows}:raise RuntimeError("identity continuity failure")
    s.put("universe",out)
    result=dict(total=len(out),statuses=dict(Counter(r["status"] for r in out)),sec_checked=len(evidence),sec_failed=0,classification_version=ELIGIBILITY_VERSION,method="targeted verified v2.1 snapshot",reviewed=len(targets),changes=changed,unresolved=[dict(ticker=r["ticker"],reason=r.get("reason")) for r in out if r["status"]=="UNRESOLVED"])
    s.put("jobs/universe-classification",dict(result,status="VERIFIED",cycle=today().isoformat()))
    return result
def eligible(s):
    if hasattr(s,"eligible_stocks"):return s.eligible_stocks()
    u=s.get("universe")
    if u is None:raise RuntimeError("UNIVERSE required")
    return {r["id"]:r for r in u if r["status"]=="ELIGIBLE"}
def queue(s,kind,day,ids):
    ids=sorted(ids);j=s.get("jobs/"+kind,{})
    if j.get("pending"):return j
    initial=not j.get("initial_complete")
    new=sorted(set(ids)-set(j.get("attempted_initial",[])))
    if initial or new:
        return dict(mode="initial",pending=new,attempted_initial=j.get("attempted_initial",[]),initial_complete=False,results={},cycle=day)
    if j.get("cycle")==day:return j
    return dict(mode="maintenance",pending=ids,attempted_initial=j.get("attempted_initial",[]),initial_complete=True,results={},cycle=day)
def market(s,r,day,*,force_full=False,expected_session=None,sessions=None):
    sid=r["id"];k="market/"+sid
    symbol=r["ticker"].replace(".","-")
    start=years_before(day,5).isoformat()
    def pull(full):
        if full:p,url=yahoo_chart(symbol,5)
        else:
            url="https://query1.finance.yahoo.com/v8/finance/chart/"+quote(symbol,safe="")+"?"+urlencode(dict(range="1mo",interval="1d",events="div,splits"))
            p=fetch(url,"Investment research",interval=1)
        n=normalize_chart(p,symbol,url,start)
        if n["currency"]!="USD":raise ValueError("currency mismatch")
        rows=active_rows("yahoo_daily",n["rows"],day)
        if not rows:raise ValueError("no completed daily bars")
        if rows[-1]["price_date"]<(day-timedelta(days=7)).isoformat():raise ValueError("stale completed daily bars")
        if n["gap_dates"]:raise ValueError("provider bar gaps")
        return rows
    if hasattr(s,"collect_partitioned_market"):
        result=s.collect_partitioned_market(r,day,pull,force_full=force_full,expected_session=expected_session,sessions=sessions)
        if result is not None:return result
    old=s.get(k,[])
    latest=latest_rows("yahoo_daily",old)
    full=force_full or not latest or max(x[0] for x in latest)<(day-timedelta(days=25)).isoformat()
    rows=pull(full)
    if not full and any((x["dividends"],x["split_factor"])!=(latest.get((x["price_date"],),{}).get("dividends",0),latest.get((x["price_date"],),{}).get("split_factor",1)) for x in rows):rows=pull(True)
    changes=delta("yahoo_daily",rows,old)
    s.put(k,active_rows("yahoo_daily",old+changes,day))
    return dict(new=len(changes),last=rows[-1]["price_date"],expected_session=expected_session)
def financial(s,r,day,*,force_refresh=False,refresh_key=None):
    sid=r["id"];k="financial/"+sid;cik=r.get("cik")
    if not cik:raise ValueError("CIK missing")
    old=s.get(k,[]);fkey="filings/"+sid;prior=s.get(fkey,[])
    submission=submissions(cik)
    current=filing_ids(submission)
    from .financial_health import audit
    schema_current=not hasattr(s,'financial_schema_version') or s.financial_schema_version(sid)==FACT_SCHEMA_VERSION
    health=audit(r,submission,old,day) if old and hasattr(s,"save_financial_health") else None
    from .filing_evidence import references
    if health is not None and submission.get("cik") is not None:health["research_sources"]=references(submission,day)
    if not force_refresh and old and current and set(current).issubset(prior) and schema_current and (health is None or health["filing_status"]=="LATEST"):
        s.put(k,active_rows("sec_facts",old,day))
        if health is not None:s.save_financial_health(sid,health)
        return dict(new=0,filing_changed=False)
    payload,url=sec_facts(cik)
    rows=extract_facts(payload,url,years_before(day,5).isoformat(),day.isoformat())["facts"]
    if not rows:raise ValueError("no usable SEC facts")
    unique={}
    for x in rows:
        from .incremental import key,clean
        kx=key("sec_facts",x)
        if kx in unique and clean(unique[kx])!=clean(x):raise ValueError("conflicting facts")
        unique[kx]=x
    changes=delta("sec_facts",list(unique.values()),old)
    merged=active_rows("sec_facts",old+changes,day)
    s.put(k,merged)
    s.put(fkey,sorted(set(prior)|set(current)))
    if hasattr(s,"save_financial_health"):
        health=audit(r,submission,merged,day)
        if submission.get("cik") is not None:health["research_sources"]=references(submission,day)
        if refresh_key:health.update(refresh_key=refresh_key,refresh_date=day.isoformat())
        s.save_financial_health(sid,health)
    return dict(new=len(changes),filing_changed=True)
def batch(s,kind,day,fn,stocks=None,*,deadline=None):
    stocks=eligible(s) if stocks is None else stocks
    j=queue(s,kind,day.isoformat(),stocks)
    if not j["pending"] and j["mode"]=="initial":j["initial_complete"]=set(stocks).issubset(j["attempted_initial"])
    s.put("jobs/"+kind,j)
    processed=0
    for sid in list(j["pending"][:BATCH]):
        if deadline is not None and time.monotonic()>=deadline:break
        try:
            if sid not in stocks:result={"status":"SKIPPED","reason":"no longer eligible"}
            else:result=dict(fn(s,stocks[sid],day),status="OK")
        except (ValueError,RuntimeError,KeyError,OSError) as e:result={"status":"FAILED","reason":str(e)[:160]}
        j["results"][sid]=result;j["pending"].remove(sid)
        if j["mode"]=="initial":j["attempted_initial"]=sorted(set(j["attempted_initial"]+[sid]))
        if not j["pending"]:j["initial_complete"]=set(stocks).issubset(j["attempted_initial"])
        processed+=1
        if processed%100==0:s.put("jobs/"+kind,j)
    s.put("jobs/"+kind,j)
    return dict(processed=processed,mode=j["mode"],pending=len(j["pending"]),initial_complete=j["initial_complete"],results=dict(Counter(x["status"] for x in j["results"].values())),failed=[sid for sid,x in j["results"].items() if x["status"]=="FAILED"])
def news_universe(s):
    stocks=eligible(s)
    extra=set(s.get("holdings",[]))|set(s.get("watchlist",[]))
    if not hasattr(s,"eligible_stocks"):
        for r in s.get("universe",[]):
            if r["id"] in extra and r.get("ticker") and r.get("listing_status")=="active":stocks[r["id"]]=r
    for r in s.get("portfolio_securities",[]):
        if r["id"] in extra and r.get("ticker"):stocks.setdefault(r["id"],r)
    missing=extra-set(stocks)
    return stocks,sorted(missing)
def run_collection(s,kind,day,fn,*,time_budget=5*3600):
    stocks,unmapped=news_universe(s) if kind=="collect-news" else (eligible(s),[])
    deadline=time.monotonic()+time_budget
    result=batch(s,kind,day,fn,stocks,deadline=deadline)
    # Initial market and financial backfill: one 1,000-name batch per
    # invocation. Maintenance and daily news drain all pending batches.
    if kind=="collect-news" or result["mode"]=="maintenance":
        while result["pending"] and time.monotonic()<deadline:
            result=batch(s,kind,day,fn,stocks)
    result["unmapped_portfolio_ids"]=unmapped
    result["checkpoint_saved"]=True
    return result
def main():
    p=argparse.ArgumentParser();p.add_argument("stage",choices=["universe","collect-market","collect-financial","collect-news","screen","analyze"]);p.add_argument("--state-dir",required=True);a=p.parse_args()
    s=State(a.state_dir);day=today()
    if a.stage=="universe":result=universe(s)
    elif a.stage=="collect-market":result=run_collection(s,a.stage,day,market)
    elif a.stage=="collect-financial":result=run_collection(s,a.stage,day,financial)
    elif a.stage=="collect-news":result=run_collection(s,a.stage,day,collect_news)
    elif a.stage=="screen":result=screen(s,day)
    else:result=analyze(s,day)
    print(json.dumps(result,sort_keys=True))
if __name__=="__main__":main()
