"""Review all flagged universe rows using SEC submissions, preserving unresolved evidence."""
import hashlib,json,threading,time
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
from .sources import fetch,sec_agent
from .universe import SnapshotStore,alias,exname,TARGET
from .object_storage import Storage
from .ingestion import canonical

REVIEW={"classification_conflict","identity_review","operating_status_review","unresolved_classification","possible_delisting_or_symbol_change"}
SPECIAL={"spac_equity","bdc_equity","other_equity"}
VERSION="sec-submissions-review-v1"
lock=threading.Lock()
last=0
def evidence(cik):
    global last
    url=f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"
    try:
        with lock:
            time.sleep(max(0,.35-(time.monotonic()-last)))
            last=time.monotonic()
        # One worker per issuer; conservative spacing plus retry interval.
        d=fetch(url,sec_agent(),interval=.3)
        if int(d.get("cik",-1))!=int(cik):raise ValueError("CIK mismatch")
        r=d.get("filings",{}).get("recent",{})
        f=[]
        for form,day,acc,doc in zip(r.get("form",[]),r.get("filingDate",[]),r.get("accessionNumber",[]),r.get("primaryDocument",[])):
            if form in {"10-K","20-F","40-F","10-Q","25","25-NSE","15-12B","8-K","6-K","S-1","F-1","S-4","F-4","N-2"}:
                f.append(dict(form=form,date=day,accession=acc,document=doc))
        return dict(cik=cik,source=url,name=d.get("name"),sic=str(d.get("sic") or ""),sic_description=d.get("sicDescription"),entity_type=d.get("entityType"),tickers=d.get("tickers") or [],exchanges=d.get("exchanges") or [],recent_filings=f[:20],annual_filings=[x for x in f if x["form"] in {"10-K","20-F","40-F"}][:2],delisting_filings=[x for x in f if x["form"] in {"25","25-NSE","15-12B"}][:5])
    except Exception as e:
        return dict(cik=cik,source=url,error=type(e).__name__+(": "+str(e) if isinstance(e,RuntimeError) else ""))
def decide(r,e):
    state=r["state"];cls=r.get("classification")
    if state=="identity_review":
        return "identity_conflict_unresolved"
    if state=="possible_delisting_or_symbol_change":
        if e and e.get("delisting_filings"):return "delisting_filing_found_security_review"
        return "absence_unconfirmed"
    if cls in {"etf","warrant","rights","preferred","debt","etn","unit","fund"}:
        return "excluded_security_evidence" if state!="classification_conflict" else "classification_conflict_review"
    if "$" in r["ticker"] and cls=="unclassified":
        return "preferred_symbol_candidate_review"
    if not e or e.get("error"):return "missing_or_failed_sec_evidence"
    sic=e.get("sic")
    if sic=="6770" or cls in {"spac_candidate","spac_equity"}:
        return "shell_or_spac_review"
    if cls=="bdc_equity" or e.get("entity_type") in {"investment","investmentCompany"}:
        return "investment_company_review"
    # SEC issuer evidence is not security-level proof. Require explicit common/ADR
    # designation and current ticker, plus annual report and non-shell SIC.
    exact=any(alias(t)==alias(r["ticker"]) for t in e.get("tickers",[]))
    if cls in {"common_equity","adr_equity"} and exact and sic and sic not in {"0","0000","6770","6722","6726"} and e.get("annual_filings"):
        return "operating_equity_supported_provisional"
    return "unresolved_security_or_operating_status"

def main():
    st=SnapshotStore();api=Storage()
    m=st.request("universe_refresh_snapshots",dict(select="snapshot_sha256,summary",chunk_no="eq.0",order="observed_at.desc",limit=1))
    if len(m)!=1:raise RuntimeError("no complete universe snapshot")
    sid=m[0]["snapshot_sha256"]
    chunks=st.request("universe_refresh_snapshots",dict(select="records,chunk_no",snapshot_sha256="eq."+sid,chunk_no="gt.0",order="chunk_no.asc",limit=1000))
    rows=[x for c in chunks for x in c["records"]]
    if len(rows)!=m[0]["summary"]["all_listings"]+m[0]["summary"]["state_counts"].get("possible_delisting_or_symbol_change",0)+m[0]["summary"]["state_counts"].get("existing_outside_scope",0):raise RuntimeError("incomplete source snapshot")
    flagged=[r for r in rows if r["state"] in REVIEW or (r["state"]=="eligible_existing" and r["classification"] in SPECIAL)]
    ciks=sorted({str(r[k]) for r in flagged for k in ("sec_cik","prior_cik") if r.get(k) and str(r[k]).isdigit()},key=int)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=dict(zip(ciks,pool.map(evidence,ciks)))
    print(json.dumps(dict(flagged=len(flagged),issuer_requests=len(ciks),issuer_success=sum(not x.get("error") for x in results.values()),issuer_failures=sum(bool(x.get("error")) for x in results.values()))),flush=True)
    records=[]
    for r in flagged:
        selected=results.get(str(r.get("sec_cik") or r.get("prior_cik")))
        status=decide(r,selected)
        ev=dict(version=VERSION,listing=r,sec_evidence=[results[str(r[k])] for k in ("sec_cik","prior_cik") if str(r.get(k)) in results and (k=="sec_cik" or r.get(k)!=r.get("sec_cik"))],status=status)
        key=r["kind"]+":"+str(r.get("exchange"))+":"+r["ticker"]
        records.append(dict(snapshot_sha256=sid,record_key=key,evidence_sha256=hashlib.sha256(canonical(ev)).hexdigest(),review_status=status,evidence=ev))
    if len({r["record_key"] for r in records})!=len(flagged):raise RuntimeError("duplicate review key")
    inserted=0
    for i in range(0,len(records),50):
        batch=records[i:i+50]
        inserted+=len(api.rest("universe_review_evidence?"+urlencode(dict(on_conflict="snapshot_sha256,record_key,evidence_sha256",select="record_key")),"POST",batch))
    saved=api.rest("universe_review_evidence?"+urlencode(dict(select="record_key,evidence_sha256,evidence",snapshot_sha256="eq."+sid,limit=1000)))
    found={(x["record_key"],x["evidence_sha256"]) for x in saved if hashlib.sha256(canonical(x["evidence"])).hexdigest()==x["evidence_sha256"]}
    if any((r["record_key"],r["evidence_sha256"]) not in found for r in records):raise RuntimeError("review evidence read-back failed")
    replay=api.rest("universe_review_evidence?"+urlencode(dict(on_conflict="snapshot_sha256,record_key,evidence_sha256",select="record_key")),"POST",records[:1])
    if replay:raise RuntimeError("review replay failed")
    print(json.dumps(dict(snapshot=sid,reviewed=len(records),inserted=inserted,replay_inserted=len(replay),states=dict(Counter(r["review_status"] for r in records)),master_stocks_modified=False,confirmed_delistings=0),sort_keys=True))
if __name__=="__main__":main()
