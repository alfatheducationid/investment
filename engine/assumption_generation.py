"""Automatic issuer-specific driver forecasts from aligned SEC financial evidence.
All projections are explicitly machine-derived hypotheses, never analyst-approved
or management guidance. Missing specialist/qualitative inputs stay unresolved.
"""
from datetime import date
from statistics import median
from .auto_valuation import number,aligned_dates
from .valuation_extended import annual_series,bridge,LABELS
from .valuation_quality import share_unit_guard
VERSION="auto-material-assumptions-v1"
OP={"general","growth","cyclical"}
FIN={"bank","insurance","brokerage"}
def evidence(value,day,sources,rationale,**extra):
    return dict(value=value,verified=True,as_of=day.isoformat(),sources=sorted(set(sources)),rationale=rationale,**extra)
def refs(rows):
    return [dict(tag=r["tag"],period=r["end"],accession=r.get("accession"),value=r["value"],unit=r["unit"],filed=r["filed"],source=r.get("source")) for r in rows]
def latest_annual(facts,tags,unit="USD",instant=False):
    return annual_series(facts,tags,unit,instant)
def recent_ytd(facts,annual,day):
    """Latest comparable fiscal YTD, same concept/unit; no fabricated TTM."""
    if not annual:return None
    anchor=annual[max(annual)]
    rows=[x for x in facts if x.get("taxonomy")==anchor.get("taxonomy") and x.get("tag")==anchor["tag"] and x.get("unit")==anchor["unit"] and x.get("start") and x.get("filed","")<=day.isoformat() and x.get("end","")<=day.isoformat() and number(x.get("value"))]
    future=[x for x in rows if x["end"]>anchor["end"] and x.get("form") in ("10-Q","10-Q/A","6-K","6-K/A") and 70<=(date.fromisoformat(x["end"])-date.fromisoformat(x["start"])).days<=300 and 0<(date.fromisoformat(x["start"])-date.fromisoformat(anchor["end"])).days<=7]
    if not future:return None
    end=max(x["end"] for x in future);c=[x for x in future if x["end"]==end];start=min(x["start"] for x in c);c=[x for x in c if x["start"]==start]
    def pick(seq):
        if not seq:return None
        filed=max(x["filed"] for x in seq);a=[x for x in seq if x["filed"]==filed]
        return a[0] if len({(x["start"],x["end"],x["value"]) for x in a})==1 else None
    cur=pick(c)
    if not cur:return None
    past=[x for x in rows if 358<=(date.fromisoformat(cur["start"])-date.fromisoformat(x["start"])).days<=372 and 358<=(date.fromisoformat(cur["end"])-date.fromisoformat(x["end"])).days<=372]
    prev=pick(past)
    if not prev:return None
    return dict(value=anchor["value"]+cur["value"]-prev["value"],period=cur["end"],facts=[anchor,cur,prev],basis="annual + current comparable YTD - prior comparable YTD")
def scale_series(values,better="high"):
    # Recent-year anchor; historical variation only measures uncertainty.
    # Not a min/median/max valuation or a claim of management guidance.
    recent=values[-1];center=(recent+median(values[-3:]))/2
    spread=median([abs(x-center) for x in values])
    low,high=center-spread,center+spread
    return (low,center,high) if better=="high" else (high,center,low)
def generate(stock,profile,facts,market,day,issuer_count,config,research,macro):
    if profile not in OP|FIN:raise ValueError("SPECIALIST_EVIDENCE_REQUIRED: "+profile)
    if research.get("status")!="EXTRACTED_EVIDENCE":raise ValueError("PRIMARY_FILING_EVIDENCE_INCOMPLETE")
    if not macro:raise ValueError("verified macro unavailable")
    facts=[x for x in facts if x.get("filed","")<=day.isoformat() and x.get("end","")<=day.isoformat()]
    share_unit_guard(facts)
    # Automatic currency/rights bridge only for uncomplicated domestic listings.
    if config.get("share_bridge"):raise ValueError("reviewed foreign or multi-class forecast required")
    _,_,sb,_=bridge(stock,facts,day,issuer_count,{})
    sources=[r["url"] for r in research["documents"].values()]
    def S(tags,unit="USD",instant=False):
        return latest_annual(facts,tags,unit,instant)
    rev=S(["Revenues","RevenueFromContractWithCustomerExcludingAssessedTax","SalesRevenueNet"])
    ni=S(["NetIncomeLossAvailableToCommonStockholdersBasic","NetIncomeLoss"])
    eq=S(["StockholdersEquity"],instant=True)
    diluted=S(["WeightedAverageNumberOfDilutedSharesOutstanding"],"shares")
    eps=S(["EarningsPerShareDiluted"],"USD/shares")
    ds=aligned_dates([rev,ni,eq,diluted,eps],3);d=ds[-1]
    latest_report=research["documents"].get("annual",{}).get("period")
    if latest_report!=d or (day-date.fromisoformat(d)).days>550:raise ValueError("LATEST_ANNUAL_DRIVER_BASIS_MISSING")
    for z in ds:
        n,sh,e=ni[z]["value"],diluted[z]["value"],eps[z]["value"]
        if sh<=0 or abs(e*sh-n)>max(abs(n),abs(e*sh),1)*.08:raise ValueError("SHARE_EPS_RECONCILIATION_REQUIRED")
    # Current outstanding shares, not diluted weighted-average denominator.
    share_rows=[x for x in facts if x.get("tag") in ("EntityCommonStockSharesOutstanding","CommonStockSharesOutstanding") and x.get("unit")=="shares" and not x.get("start") and number(x.get("value")) and x["value"]>0 and 0<=(day-date.fromisoformat(x["end"])).days<=180]
    if not share_rows:raise ValueError("CURRENT_SHARE_COUNT_REQUIRED")
    latest=max(x["end"] for x in share_rows);share_rows=[x for x in share_rows if x["end"]==latest]
    if len({x["value"] for x in share_rows})!=1:raise ValueError("CURRENT_SHARE_CLASS_RECONCILIATION_REQUIRED")
    share=max(share_rows,key=lambda x:x["filed"]);shares=share["value"]
    if not .5<=shares/diluted[d]["value"]<=2:raise ValueError("MATERIAL_SHARE_CHANGE_REVIEW")
    pref=S(["PreferredStockValue","PreferredStockCarryingValue"],instant=True)
    if d not in pref:
        # No missing preferred balance assumed to be zero. Only explicit
        # common-equity evidence or verified capital config may fill this.
        raise ValueError("COMMON_EQUITY_OR_EXPLICIT_PREFERRED_BALANCE_REQUIRED")
    common=eq[d]["value"]-pref[d]["value"]
    if common<=0:raise ValueError("NONPOSITIVE_COMMON_EQUITY")
    filing=research["documents"].get("interim",{})
    current={}
    if filing.get("period","")>d:
        for k,seq in (("revenue",rev),("net_income",ni)):
            x=recent_ytd(facts,seq,day)
            if not x or x["period"]!=filing["period"]:raise ValueError("LATEST_INTERIM_"+k.upper()+"_BRIDGE_REQUIRED")
            current[k]=x
        if rev[d]["value"]<=0 or current["revenue"]["value"]<=0:raise ValueError("INVALID_REVENUE")
        # Unusual interim shifts require interpretation, not automatic normalization.
        r=current["revenue"]["value"]/rev[d]["value"]-1
        if abs(r)>.35 or ni[d]["value"]*current["net_income"]["value"]<=0 or abs(current["net_income"]["value"]-ni[d]["value"])>max(abs(ni[d]["value"]),1)*.5:raise ValueError("MATERIAL_INTERIM_CHANGE_REQUIRES_REVIEW")
    all_sources=sources+sorted({x["source"] for x in facts if isinstance(x.get("source"),str) and x["source"].startswith("https://")})[:3]
    def ev(v,why,rows=()):
        return evidence(v,day,all_sources,why,reported_inputs=refs(rows),origin="AUTOMATED_ESTIMATE_NOT_GUIDANCE")
    capital=dict(ev(None,"SEC reported capital references; constant current listed shares; dilution beyond current basis not forecast"),stock_id=stock["id"],currency="USD",shares=shares,share_reference=dict(accession=share["accession"],period=share["end"],tag=share["tag"],value=shares),period_end=d,input_evidence={})
    def cap(k,v,why,rows):
        capital[k]=v;capital["input_evidence"][k]=ev(v,why,rows)
    # Terminal growth is a conservative zero-nominal-growth convention until
    # a sourced terminal reinvestment/industry trajectory can support growth.
    # Never present this as a fact about the company.
    sc={k:{"terminal_growth":ev(0,"Conservative zero nominal terminal growth convention; not issuer guidance or a universal fair-value claim")} for k in LABELS}
    def assign(k,vals,why,rows):
        for label,val in zip(LABELS,vals):sc[label][k]=ev(val,why,rows)
    def path(a,b):return {"year1":a,"year5":b}
    if profile in OP:
        ebit=S(["OperatingIncomeLoss"]);tax=S(["IncomeTaxExpenseBenefit"]);da=S(["DepreciationDepletionAndAmortization"]);capex=S(["PaymentsToAcquirePropertyPlantAndEquipment","PurchaseOfPropertyAndEquipment"])
        ar=S(["AccountsReceivableNetCurrent"],instant=True);inv=S(["InventoryNet"],instant=True);ap=S(["AccountsPayableCurrent"],instant=True)
        debt1=S(["LongTermDebtNoncurrent"],instant=True);debt2=S(["DebtCurrent"],instant=True);cash=S(["CashAndCashEquivalentsAtCarryingValue"],instant=True);interest=S(["InterestExpense","InterestAndDebtExpense"])
        ds=aligned_dates([rev,ni,eq,ebit,tax,da,capex,ar,inv,ap,debt1,debt2,cash,interest],4)
        if ds[-1]!=d:raise ValueError("LATEST_OPERATING_DRIVERS_MISSING")
        # Annual operating balance is not silently combined with a different TTM.
        # Recent comparable YTD trend anchors next-year revenue growth.
        for z in ds:
            if rev[z]["value"]<=0 or ebit[z]["value"]<=0 or ni[z]["value"]+tax[z]["value"]<=0:raise ValueError("LOSS_OR_TURNAROUND_REQUIRES_EVIDENCE")
        base_rev=rev[d]["value"];debt=debt1[d]["value"]+debt2[d]["value"]
        if min(debt,cash[d]["value"],interest[d]["value"])<0 or (debt==0 and interest[d]["value"]!=0):raise ValueError("DEBT_INTEREST_RECONCILIATION_REQUIRED")
        price=max((x for x in market if number(x.get("close")) and x["close"]>0),key=lambda x:x["price_date"],default={})
        if not price or (day-date.fromisoformat(price["price_date"])).days>7:raise ValueError("CAPITAL_WEIGHT_PRICE_REQUIRED")
        cap("revenue",base_rev,"Latest common annual basis",[rev[d]])
        cap("debt",debt,"Explicit current plus noncurrent debt",[debt1[d],debt2[d]])
        cap("cash",cash[d]["value"],"Reported cash",[cash[d]])
        cap("cost_debt",interest[d]["value"]/debt if debt else 0,"Historical interest expense / reported debt proxy",[interest[d],debt1[d],debt2[d]])
        cap("capital_weight_equity",price["close"]*shares,"Observed market capitalization, dated "+price["price_date"],[share])
        growth=[rev[y]["value"]/rev[x]["value"]-1 for x,y in zip(ds,ds[1:])]
        if current:growth.append(current["revenue"]["value"]/base_rev-1)
        if any(not -.5<x<.75 for x in growth):raise ValueError("NONCOMPARABLE_GROWTH_REQUIRES_REVIEW")
        assign("revenue_growth",[path(x,0) for x in scale_series(growth)],"Latest growth and recent median anchor, observed dispersion; fades linearly to zero",[rev[z] for z in ds]+(current.get("revenue") or {}).get("facts",[]))
        for name,seq,better in (("ebit_margin",ebit,"high"),("depreciation_pct_revenue",da,"high"),("capex_pct_revenue",capex,"low")):
            a=[seq[z]["value"]/rev[z]["value"] for z in ds]
            vals=scale_series(a,better)
            if any(x<0 or x>1 for x in vals):raise ValueError("INVALID_OR_VOLATILE_"+name.upper())
            assign(name,[path(x,x) for x in vals],"Recent reported ratios with observed dispersion, held constant; no management forecast",[seq[z] for z in ds]+[rev[z] for z in ds])
        tr=[tax[z]["value"]/(ni[z]["value"]+tax[z]["value"]) for z in ds]
        if any(not 0<=x<=1 for x in tr):raise ValueError("TAX_BASIS_REQUIRES_REVIEW")
        assign("tax_rate",[path(x,x) for x in scale_series(tr,"low")],"Reported effective tax ratios; no invented statutory rate",[tax[z] for z in ds]+[ni[z] for z in ds])
        nwc={z:ar[z]["value"]+inv[z]["value"]-ap[z]["value"] for z in ds}
        changes=[(nwc[y]-nwc[x])/rev[y]["value"] for x,y in zip(ds,ds[1:])]
        assign("delta_nwc_pct_revenue",[path(x,0) for x in scale_series(changes,"low")],"Observed AR + inventory - AP change proxy, fades to zero at zero growth",[r[z] for r in (ar,inv,ap,rev) for z in ds])
        # Terminal ROIC reference; zero growth does not require new reinvestment.
        invested=common+debt-cash[d]["value"]
        if invested<=0:raise ValueError("INVESTED_CAPITAL_REVIEW")
        roic=ebit[d]["value"]*(1-tr[-1])/invested
        assign("terminal_roic",[roic]*3,"Latest NOPAT / common equity plus debt less cash proxy",[ebit[d],tax[d],eq[d],debt1[d],debt2[d],cash[d]])
        method="FCFF"
    else:
        # Financial firms require explicit regulatory/capital review rather
        # than treating historical cash flows as distributable to owners.
        raise ValueError("FINANCIAL_REGULATORY_CAPITAL_AND_DRIVER_REVIEW_REQUIRED")
    p=research["documents"]["annual"]["passages"]
    q=dict(ev(None,"Machine-generated source-backed forecast candidates, not reviewed investment research"),stock_id=stock["id"],profile=profile,method=method,
        business_model=p["business"],competitive_position=p["competition"],material_risks=p["risk"],driver_rationale="Reported aligned driver ratios, recent comparable interim check, observed scenario variation and explicit terminal convention.",
        capital_basis=capital,scenarios=sc,origin=VERSION,source_review="MACHINE_EXTRACTED_NOT_ANALYST_REVIEWED",limitations=["No semantic guidance or event-exhibit interpretation","Latest annual operating balance retained; interim growth check does not fully update every line","Constant shares and proxy working capital/cost of debt","Zero terminal growth convention; not a forecast of actual growth"])
    return q
