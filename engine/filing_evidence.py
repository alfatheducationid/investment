"""Primary filing references from SEC submissions already collected.
Do not download the same filing per ticker or infer that a reference is reviewed.
"""
from datetime import date,timedelta
import re
from urllib.parse import quote
VERSION="filing-evidence-v1"
ANNUAL={"10-K","10-K/A","20-F","20-F/A","40-F","40-F/A"}
PERIODIC=ANNUAL|{"10-Q","10-Q/A"}
EVENT={"8-K","8-K/A","6-K","6-K/A"}
def references(sub,day):
    cik=int(sub["cik"]);recent=sub.get("filings",{}).get("recent",{})
    rows=[]
    for acc,form,period,filed,doc in zip(*(recent.get(k,[]) for k in ("accessionNumber","form","reportDate","filingDate","primaryDocument"))):
        if form not in PERIODIC|EVENT or not re.fullmatch(r"\d{10}-\d{2}-\d{6}",str(acc)) or not re.fullmatch(r"[A-Za-z0-9._-]+",str(doc)):continue
        try:
            d=date.fromisoformat(filed)
            if d>day:continue
        except (ValueError,TypeError):continue
        rows.append(dict(accession=acc,form=form,period=period,filed=filed,url="https://www.sec.gov/Archives/edgar/data/"+str(cik)+"/"+acc.replace("-","")+"/"+quote(doc,safe=""),review_status="SOURCE_REFERENCE_ONLY"))
    rows.sort(key=lambda x:(x["filed"],x["accession"]),reverse=True)
    annual=next((r for r in rows if r["form"] in ANNUAL),None)
    interim=next((r for r in rows if r["form"] in PERIODIC-ANNUAL),None)
    recent_events=[r for r in rows if r["form"] in EVENT and date.fromisoformat(r["filed"])>=day-timedelta(days=89)]
    return dict(version=VERSION,cik=cik,sic=sub.get("sic"),industry=sub.get("sicDescription"),annual=annual,interim=interim,events=recent_events[:20],event_count=len(recent_events),event_reference_cap=20,status="REFERENCES_AVAILABLE" if annual else "ANNUAL_REFERENCE_MISSING")
