"""Financial freshness is evidence of the latest periodic SEC filing, not age of a DB write."""
from datetime import datetime,timezone,date
from .analytics import fundamentals,profile,PROFILES

VERSION="financial-health-v2"
PERIODIC={"10-K","10-Q","20-F","40-F","10-K/A","10-Q/A","20-F/A","40-F/A"}
ANNUAL={"10-K","20-F","40-F","10-K/A","20-F/A","40-F/A"}

def reports(sub,day):
    recent=sub.get("filings",{}).get("recent",{})
    rows=[]
    for acc,form,period,filed in zip(recent.get("accessionNumber",[]),recent.get("form",[]),recent.get("reportDate",[]),recent.get("filingDate",[])):
        if form not in PERIODIC or not acc:continue
        try:
            if date.fromisoformat(period)>date.fromisoformat(filed) or date.fromisoformat(filed)>day:continue
        except (ValueError,TypeError):continue
        rows.append(dict(accession=acc,form=form,period=period,filed=filed))
    rows.sort(key=lambda x:(x["period"],x["filed"],x["accession"]))
    return rows

def audit(stock,sub,facts,day):
    rows=reports(sub,day)
    latest=rows[-1] if rows else None
    annual=next((x for x in reversed(rows) if x["form"] in ANNUAL),None)
    periodic_facts=[x for x in facts if x.get("form") in PERIODIC and x.get("end") and x.get("filed","")<=day.isoformat()]
    stored=max((x["end"] for x in periodic_facts),default=None)
    matched=bool(latest and any(x.get("accession")==latest["accession"] and x["end"]==latest["period"] for x in periodic_facts))
    # A filing accession in the collector checkpoint alone is not evidence.
    status="UNVERIFIED" if not latest else "LATEST" if matched else "STALE" if stored and stored<latest["period"] else "FILING_UNVERIFIED"
    metrics=fundamentals(facts)
    required=list(PROFILES.get(profile(stock),{}))
    missing=[k for k in required if metrics.get(k) is None]
    not_applicable={}
    if "net_income_growth" in missing and metrics.get("earnings_growth_context") in ("ZERO_BASE","TURNAROUND","LOSS_NARROWED","LOSS_WIDENED","LOSS_UNCHANGED"):
        not_applicable["net_income_growth"]=metrics["earnings_growth_context"]
    # Keep N/A separate from truly missing, while preserving incomplete status
    # until the existing scoring policy has approved treatment of these cases.
    gaps=[k for k in missing if k not in not_applicable]
    basis=metrics.get("period_end")
    annual_status="UNVERIFIED" if not annual or not basis else "LATEST" if basis==annual["period"] else "STALE" if basis<annual["period"] else "UNVERIFIED"
    forms=stock.get("issuer_evidence",{}).get("recent_forms",[])
    foreign=bool(set(forms)&{"20-F","40-F"} or latest and latest["form"].split("/")[0] in {"20-F","40-F"})
    # 6-K reports may include interim financials or nonfinancial disclosures.
    # Latest periodic report does not certify all foreign interim reporting.
    return dict(version=VERSION,checked_at=datetime.now(timezone.utc).isoformat(),filing_status=status,latest_filing=latest,latest_annual=annual,stored_period=stored,annual_basis=basis,annual_status=annual_status,required_metrics=required,missing_metrics=gaps,not_applicable_metrics=not_applicable,unavailable_metrics=missing,metric_currency=metrics.get("currency"),metric_version=metrics.get("metric_version"),metric_status="COMPLETE" if required and not missing else "INCOMPLETE" if required else "UNVERIFIED",foreign_interim_unverified=foreign,source="SEC submissions + archived companyfacts accession")

def retryable(reason):
    return any(x in str(reason).lower() for x in ("http 408","http 429","http 500","http 502","http 503","http 504","connection failed","transport failure","cooldown","private object unavailable"))
