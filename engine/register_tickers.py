"""Register only completed eligible candidates with fresh listing/SEC/Yahoo checks."""
import json,re
from urllib.parse import urlencode
from .object_storage import Storage
from .universe import directory,BASE,exname
from .sources import fetch,sec_agent,yahoo_chart

def get(s,t,params):return s.rest(t+"?"+urlencode(params))
def main():
    s=Storage();s.capacity()
    runs=get(s,"universe_eligibility_runs",dict(select="run_sha256,snapshot_sha256",order="completed_at.desc",limit=1))
    if len(runs)!=1:raise RuntimeError("completed eligibility run required")
    run=runs[0]
    candidates=get(s,"universe_eligibility",dict(select="ticker,exchange,record_key,evidence_sha256,classification",run_sha256="eq."+run["run_sha256"],registration_required="eq.true",status="eq.ELIGIBLE",order="ticker.asc",limit=1000))
    live={}
    for fn,nasdaq in (("nasdaqlisted.txt",True),("otherlisted.txt",False)):
        rows,_,_=directory(fetch(BASE+fn,"Investment research",json_body=False),nasdaq)
        for row in rows:live.setdefault((row["ticker"],row["exchange"]),[]).append(row)
    report=[]
    for c in candidates:
        t=c["ticker"];out=dict(ticker=t,status="UNRESOLVED")
        try:
            ev=get(s,"universe_review_evidence",dict(select="evidence",snapshot_sha256="eq."+run["snapshot_sha256"],record_key="eq."+c["record_key"],evidence_sha256="eq."+c["evidence_sha256"]))
            if len(ev)!=1:raise ValueError("missing eligibility evidence")
            listing=ev[0]["evidence"]["listing"];cik=listing["sec_cik"]
            if not str(cik).isdigit():raise ValueError("missing CIK")
            matches=live.get((t,c["exchange"]),[])
            if len(matches)!=1 or matches[0]["etf_flag"]!="N":raise ValueError("current listing mismatch")
            if not re.search(r"\b(?:common stock|common shares|ordinary shares|ordinary stock)\b",matches[0]["company_name"],re.I):raise ValueError("security class not explicit")
            source=f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"
            d=fetch(source,sec_agent(),interval=.3)
            if int(d["cik"])!=int(cik):raise ValueError("SEC CIK mismatch")
            pairs=list(zip(d.get("tickers") or [],d.get("exchanges") or []))
            if not any(t==sym and exname(ex)==c["exchange"] for sym,ex in pairs):raise ValueError("SEC current ticker/exchange mismatch")
            if str(d.get("sic") or "") in {"","0000","6770","6722","6726"} or d.get("entityType")=="investment":raise ValueError("operating status not supported")
            y,_=yahoo_chart(t,1)
            result=(y.get("chart") or {}).get("result") or []
            if len(result)!=1:raise ValueError("Yahoo missing result")
            meta=result[0]["meta"]
            if meta.get("symbol")!=t or meta.get("currency")!="USD" or meta.get("instrumentType")!="EQUITY":raise ValueError("Yahoo symbol/currency/type mismatch")
            exchange=meta.get("exchangeName")
            allowed={"NASDAQ":{"NMS","NGM","NCM","NASDAQ"},"NYSE":{"NYQ","NYSE"},"NYSE American":{"ASE","AMEX"}}
            if exchange not in allowed[c["exchange"]]:raise ValueError("Yahoo exchange mismatch")
            prior=get(s,"stocks",dict(select="id,ticker,cik",cik="eq."+str(cik),limit=1000))
            prior=[x for x in prior if x["ticker"]!=t]
            existing=get(s,"stocks",dict(select="id,ticker,cik,exchange,asset_type,currency,listing_status,metadata",ticker="eq."+t,limit=2))
            if not existing:
                s.capacity()
                row=dict(ticker=t,company_name=d["name"],cik=str(cik),exchange=c["exchange"],asset_type="stock",currency="USD",listing_status="active",
                         metadata=dict(security_class=c["classification"],eligible_for_screening=True,registration_run=run["run_sha256"],sic=str(d["sic"]),sec_source=source,prior_issuer_tickers=[x["ticker"] for x in prior],history_continuity="review_required" if prior else "new_listing_no_prior_issuer_match"))
                # Explicit identity column is omitted: database generates it.
                inserted=s.rest("stocks?on_conflict=ticker&select=id,ticker","POST",[row])
            else:inserted=[]
            read=get(s,"stocks",dict(select="id,ticker,cik,exchange,asset_type,currency,listing_status,metadata",ticker="eq."+t,limit=2))
            if len(read)!=1 or str(int(read[0]["cik"]))!=str(int(cik)) or read[0]["exchange"]!=c["exchange"] or read[0]["currency"]!="USD" or read[0]["asset_type"]!="stock" or read[0]["listing_status"]!="active":raise ValueError("registered identity mismatch")
            out.update(status="REGISTERED",stock_id=read[0]["id"],inserted=len(inserted),history_continuity=read[0]["metadata"].get("history_continuity"),prior_issuer_count=len(prior))
        except Exception as e:
            out["reason"]=str(e) if isinstance(e,(ValueError,RuntimeError)) else type(e).__name__
        report.append(out)
        print(json.dumps(out),flush=True)
    print(json.dumps(dict(attempted=len(report),registered=sum(x["status"]=="REGISTERED" for x in report),unresolved=sum(x["status"]!="REGISTERED" for x in report),inserted=sum(x.get("inserted",0) for x in report),historical_relink=False)))
if __name__=="__main__":main()
