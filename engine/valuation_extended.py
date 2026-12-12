"""Evidence-gated additional valuation methods and scenario return contract.
Never equate intrinsic value upside with a forecast holding-period return.
"""
from datetime import date
from statistics import median
from math import isfinite
from .auto_valuation import build,MACRO,series,v,aligned_dates,evidence,rates,pct,number
from .incremental import latest_rows
from .analytics import value_model
VERSION="auto-valuation-v2-provisional"
LABELS=("bear","base","bull")

def bridge(stock,facts,day,issuer_listings,config):
    # Automatic domestic single-class path. SEC may list non-equity securities
    # (e.g. bonds) on the same venue; distinct venues, not repeated venue names.
    ev=stock.get("issuer_evidence",{});forms=ev.get("recent_forms",[])
    domestic=stock.get("classification") in ("common_equity","reit_equity") and issuer_listings==1 and "10-K" in forms and not set(forms)&{"20-F","40-F"} and len(set(ev.get("sec_exchanges",[])))==1 and stock.get("currency")=="USD"
    if domestic:
        return dict(stock,classification="common_equity",issuer_evidence=dict(ev,sec_exchanges=list(set(ev.get("sec_exchanges",[]))))),facts,dict(source="SEC issuer/listing classification",ordinary_per_listed=1,currency="USD",status="PROVISIONAL_DOMESTIC"),1
    q=config.get("share_bridge") or {}
    if not q.get("source") or not q.get("verified") or not q.get("as_of") or q.get("stock_id")!=stock.get("id"):
        raise ValueError("share/ADS or multi-class bridge requires issuer evidence")
    if not 0<q.get("ordinary_per_listed",0) or q.get("reporting_currency")!="USD" or not q.get("equal_economic_rights") or not 0<=(day-date.fromisoformat(q["as_of"])).days<=365:
        raise ValueError("share bridge currency/ratio/economic rights unresolved")
    # USD statements only; denominator conversion, never convert FX implicitly.
    ratio=q["ordinary_per_listed"]
    transformed=[dict(x,value=x["value"]/ratio) if x.get("unit")=="shares" else dict(x,value=x["value"]*ratio) if x.get("unit")=="USD/shares" else x for x in facts]
    synthetic=dict(stock,classification="common_equity",currency="USD",issuer_evidence={"recent_forms":["10-K"],"sec_exchanges":[stock.get("exchange") or "verified"]})
    return synthetic,transformed,dict(q,status="VERIFIED_INPUT_PROVISIONAL_MODEL"),1

def annual_series(facts,tags,unit="USD",instant=False):
    # Same concept and taxonomy per series; allow USD annual IFRS if explicitly
    # bridged. No currency conversions, no mixed concepts across periods.
    from collections import defaultdict
    seq=[]
    for tag in tags:
        for tax in ("us-gaap","ifrs-full"):
            grouped=defaultdict(list)
            for x in facts:
                if x.get("tag")!=tag or x.get("taxonomy")!=tax or x.get("unit")!=unit or x.get("form") not in ("10-K","10-K/A","20-F","20-F/A","40-F","40-F/A") or not number(x.get("value")):continue
                if instant:
                    if x.get("start"):continue
                elif not x.get("start") or not 330<=(date.fromisoformat(x["end"])-date.fromisoformat(x["start"])).days+1<=400:continue
                grouped[x["end"]].append(x)
            out={}
            for d,items in grouped.items():
                filed=max(x["filed"] for x in items)
                latest=[x for x in items if x["filed"]==filed]
                if len({(x.get("start"),x["value"]) for x in latest})==1:out[d]=latest[0]
            seq.append(out)
    return max(seq,key=lambda x:(len(x),max(x,default="")),default={})

def context(stock,facts,market,benchmark,day,macro,share_bridge):
    facts=[x for x in facts if x.get("filed","")<=day.isoformat() and x.get("end","")<=day.isoformat()]
    prices=[x for x in latest_rows("yahoo_daily",market).values() if x["price_date"]<=day.isoformat() and number(x.get("close")) and x["close"]>0]
    if not prices:raise ValueError("missing valid share price")
    last=max(prices,key=lambda x:x["price_date"])
    ke,b,n=rates(prices,benchmark,day,macro)
    out=dict(version=VERSION,status="PROVISIONAL",decision_ready=False,share_basis="issuer common-equivalent shares per listed security; economic rights/dilution require review",share_bridge=share_bridge,
      macro=macro,beta=b,beta_months=n,cost_equity=ke,price=last["close"],price_date=last["price_date"],scenario_probabilities=None,
      sources=[macro["source"],"Yahoo Finance issuer and SPY adjusted close","SEC EDGAR companyfacts",share_bridge["source"]],
      limitations=["historical scenarios are not management forecasts","provisional share basis and constant dilution","not a trade signal"])
    return facts,out

def share_series(facts):
    S=annual_series
    for tags,instant in ((["WeightedAverageNumberOfDilutedSharesOutstanding","DilutedWeightedAverageShares"],False),(["WeightedAverageNumberOfSharesOutstandingBasic","BasicWeightedAverageShares"],False),(["CommonStockSharesOutstanding"],True)):
        rows=S(facts,tags,"shares",instant)
        if len(rows)>=3:return rows
    return {}

def operating_model(facts,out):
    S=annual_series
    shares=share_series(facts)
    rev=S(facts,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet","Revenue"])
    cfo=S(facts,["NetCashProvidedByUsedInOperatingActivities","CashFlowsFromUsedInOperatingActivities"])
    cap=S(facts,["PaymentsToAcquirePropertyPlantAndEquipment","PurchaseOfPropertyAndEquipment","PurchaseOfPropertyPlantAndEquipment"])
    interest=S(facts,["InterestExpense","InterestAndDebtExpense"])
    tax=S(facts,["IncomeTaxExpenseBenefit","IncomeTaxExpenseContinuingOperations"])
    ni=S(facts,["NetIncomeLoss","ProfitLoss"])
    cash=S(facts,["CashAndCashEquivalentsAtCarryingValue","CashAndCashEquivalents"],instant=True)
    noncurrent=S(facts,["LongTermDebtNoncurrent"],instant=True)
    current=S(facts,["DebtCurrent"],instant=True)
    ds=aligned_dates([rev,cfo,cap,interest,tax,ni],3)
    d=ds[-1]
    if any(d not in x for x in (shares,cash,noncurrent,current)):raise ValueError("explicit current/noncurrent debt, cash or shares unavailable")
    if v(shares,d)<=0 or min(v(cash,d),v(noncurrent,d),v(current,d))<0:raise ValueError("invalid capital bridge")
    tax_rates=[]
    for z in ds:
        pretax=v(ni,z)+v(tax,z)
        if v(rev,z)<=0 or min(v(cap,z),v(interest,z))<0 or pretax<=0 or not 0<=v(tax,z)/pretax<=1:raise ValueError("invalid tax or operating cash flow basis")
        tax_rates.append(v(tax,z)/pretax)
    margins=[(v(cfo,z)-v(cap,z)+v(interest,z)*(1-t))/v(rev,z) for z,t in zip(ds,tax_rates)]
    if min(margins)<=0:raise ValueError("nonpositive FCFF proxy")
    debt=v(current,d)+v(noncurrent,d);netdebt=debt-v(cash,d)
    if debt==0 and v(interest,d)>0:raise ValueError("interest/debt inconsistency")
    kd=v(interest,d)/debt if debt else 0
    if kd>1:raise ValueError("interest/debt inconsistency")
    equity=out["price"]*v(shares,d);ke=out["cost_equity"]
    wacc=(equity*ke+debt*kd*(1-tax_rates[-1]))/(equity+debt)
    growth=[v(rev,y)/v(rev,x)-1 for x,y in zip(ds,ds[1:])]
    g=max(0,min(median(growth),out["macro"]["risk_free"],wacc*.5))
    scenarios={}
    for label,rg,margin in zip(LABELS,pct(growth),pct(margins)):
        revenue=v(rev,d);flows=[]
        for i in range(1,6):
            revenue*=1+rg+(g-rg)*i/5;flows.append(revenue*margin)
        scenarios[label]=dict(cashflows=flows,discount_rate=wacc,terminal_growth=g,shares=v(shares,d),net_debt=netdebt)
    return dict(out,method="FCFF",scenarios=scenarios,period_end=d,financial_evidence=evidence(dict(shares=shares,revenue=rev,cfo=cfo,capex=cap,interest=interest,tax=tax,net_income=ni,cash=cash,noncurrent_debt=noncurrent,current_debt=current),ds),assumption_basis=dict(growth_history=growth,fcff_proxy_margin_history=margins,terminal_growth=g,wacc=wacc,share_concept=shares[d]["tag"]),limitations=out["limitations"]+["current debt aggregate plus explicit noncurrent long-term debt; leases and preferred equity require review","FCFF proxy uses interest expense instead of cash interest","basic or outstanding shares when diluted history missing, dilution not modeled"])

def cashflow_model(facts,out,profile):
    S=annual_series
    shares=S(facts,["WeightedAverageNumberOfDilutedSharesOutstanding","DilutedWeightedAverageShares"],"shares")
    rev=S(facts,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet","Revenue"])
    cfo=S(facts,["NetCashProvidedByUsedInOperatingActivities","CashFlowsFromUsedInOperatingActivities"])
    cap=S(facts,["PaymentsToAcquirePropertyPlantAndEquipment","PurchaseOfPropertyAndEquipment","PurchaseOfPropertyPlantAndEquipment"])
    issuance=S(facts,["ProceedsFromIssuanceOfLongTermDebt","ProceedsFromIssuanceOfDebt"])
    repayment=S(facts,["RepaymentsOfLongTermDebt","RepaymentsOfDebt"])
    net=S(facts,["ProceedsFromRepaymentsOfShortTermDebt","ProceedsFromRepaymentsOfDebt"])
    ds=aligned_dates([shares,rev,cfo,cap,issuance,repayment,net],3)
    if any(v(shares,d)<=0 or v(rev,d)<=0 or min(v(cap,d),v(issuance,d),v(repayment,d))<0 for d in ds):raise ValueError("invalid FCFE inputs")
    # Explicit short-term net borrowing and long issuance/repayment required.
    # Generic debt issuance/repayment may overlap net debt, so reject ambiguity.
    if any(issuance[d]["tag"]!="ProceedsFromIssuanceOfLongTermDebt" or repayment[d]["tag"]!="RepaymentsOfLongTermDebt" or net[d]["tag"]!="ProceedsFromRepaymentsOfShortTermDebt" for d in ds):raise ValueError("overlapping debt flow concepts")
    margins=[(v(cfo,d)-v(cap,d)+v(issuance,d)-v(repayment,d)+v(net,d))/v(rev,d) for d in ds]
    if min(margins)<=0:raise ValueError("nonpositive historical FCFE requires custom forecasts")
    growth=[v(rev,y)/v(rev,x)-1 for x,y in zip(ds,ds[1:])]
    ke=out["cost_equity"];g=max(0,min(median(growth),out["macro"]["risk_free"],ke*.5))
    d=ds[-1];scen={}
    for label,rg,m in zip(LABELS,pct(growth),pct(margins)):
        revenue=v(rev,d);cf=[]
        for i in range(1,6):
            revenue*=1+rg+(g-rg)*i/5;cf.append(revenue*m)
        scen[label]=dict(cashflows=cf,discount_rate=ke,terminal_growth=g,shares=v(shares,d))
    return dict(out,method="FCFE",scenarios=scen,period_end=d,financial_evidence=evidence(dict(shares=shares,revenue=rev,cfo=cfo,capex=cap,issuance=issuance,repayment=repayment,net_short_debt=net),ds),assumption_basis=dict(growth_history=growth,fcfe_margin_history=margins,terminal_growth=g),limitations=out["limitations"]+["reported debt cash flow coverage required; no assumed zero net borrowing","for regulated businesses distributable regulatory capital still requires review"])

def equity_model(facts,out,profile):
    S=annual_series
    shares=S(facts,["WeightedAverageNumberOfDilutedSharesOutstanding","DilutedWeightedAverageShares"],"shares")
    ni=S(facts,["NetIncomeLoss","ProfitLoss"])
    eq=S(facts,["StockholdersEquity","Equity"],instant=True)
    ds=aligned_dates([shares,ni,eq],3)
    if any(v(shares,d)<=0 or v(eq,d)<=0 for d in ds):raise ValueError("nonpositive equity or shares")
    roe=[v(ni,y)/((v(eq,x)+v(eq,y))/2) for x,y in zip(ds,ds[1:])]
    eps=[v(ni,d)/v(shares,d) for d in ds]
    bv=[v(eq,d)/v(shares,d) for d in ds]
    if min(roe)<=0 or min(eps)<=0:raise ValueError("loss-making equity model needs custom forecasts")
    ke=out["cost_equity"];g=max(0,min(median([y/x-1 for x,y in zip(bv,bv[1:])]),out["macro"]["risk_free"],min(roe)*.5,ke*.5))
    scen={}
    for label,r,e in zip(LABELS,pct(roe),pct(eps)):
        if profile=="cyclical":scen[label]=dict(per_share_metric=e,multiple=(1+g)*(1-g/r)/(ke-g))
        else:scen[label]=dict(book_value_per_share=bv[-1],cost_equity=ke,terminal_growth=g,sustainable_roe=r)
    return dict(out,method="normalized_earnings" if profile=="cyclical" else "residual_income",scenarios=scen,period_end=ds[-1],financial_evidence=evidence(dict(shares=shares,net_income=ni,equity=eq),ds),assumption_basis=dict(roe_history=roe,eps_history=eps,terminal_growth=g),limitations=out["limitations"]+["book equity may include preferred capital; common-equity bridge requires review","constant terminal ROE proxy; not an industry calibrated forecast"])

def dividend_model(facts,out):
    S=annual_series
    div=S(facts,["CommonStockDividendsPerShareDeclared","PaymentsOfDividendsPerShare"],"USD/shares")
    shares=S(facts,["WeightedAverageNumberOfDilutedSharesOutstanding","DilutedWeightedAverageShares"],"shares")
    cfo=S(facts,["NetCashProvidedByUsedInOperatingActivities","CashFlowsFromUsedInOperatingActivities"])
    cap=S(facts,["PaymentsToAcquirePropertyPlantAndEquipment","PurchaseOfPropertyPlantAndEquipment"])
    ds=aligned_dates([div,shares,cfo,cap],3)
    if any(v(div,d)<=0 or v(shares,d)<=0 or v(cap,d)<0 or (v(cfo,d)-v(cap,d))<v(div,d)*v(shares,d) for d in ds):raise ValueError("dividend coverage not established")
    rates_=[v(div,y)/v(div,x)-1 for x,y in zip(ds,ds[1:])]
    ke=out["cost_equity"];scen={}
    for label,g in zip(LABELS,pct(rates_)):
        g=max(-.5,min(g,out["macro"]["risk_free"],ke*.5))
        scen[label]=dict(next_dividend=v(div,ds[-1])*(1+g),discount_rate=ke,terminal_growth=g)
    return dict(out,method="DDM",scenarios=scen,period_end=ds[-1],financial_evidence=evidence(dict(dividends=div,shares=shares,cfo=cfo,capex=cap),ds),assumption_basis=dict(dividend_growth=rates_),limitations=out["limitations"]+["DDM fallback; AFFO and real estate NAV not established"])

def specialist(out,profile,config,day):
    q=config.get("specialist_inputs") or {}
    if not q.get("verified") or not q.get("sources") or not q.get("as_of") or not 0<=(day-date.fromisoformat(q["as_of"])).days<=180:raise ValueError("specialist issuer inputs unavailable")
    method=q.get("method");allowed={"reit":{"AFFO","NAV"},"crypto":{"NAV","SOTP"},"brokerage":{"FCFE","residual_income"}}.get(profile,set())
    if method not in allowed:raise ValueError("specialist method not appropriate for profile")
    # Scenarios must be supplied with documented issuer evidence; the generic
    # calculator validates their units, denominators, positive value and order.
    m=dict(out,method=method,scenarios=q["scenarios"],period_end=q["as_of"],sources=out["sources"]+q["sources"],financial_evidence=q.get("financial_evidence",[]),assumption_basis=q.get("assumption_basis",{}))
    if not m["financial_evidence"] or not m["assumption_basis"]:raise ValueError("specialist evidence/assumptions missing")
    return m

def build_extended(stock,profile,facts,market,benchmark,day,*,macro=MACRO,issuer_listings=1,config=None):
    config=config or {}
    if not facts or not market:raise ValueError("missing financial or market history")
    from .valuation_quality import share_unit_guard
    share_unit_guard(facts)
    if profile not in ("general","growth","cyclical","bank","insurance","brokerage","reit","crypto"):raise ValueError("unresolved business model")
    stock2,facts2,sb,count=bridge(stock,facts,day,issuer_listings,config)
    errors=[]
    if profile in ("general","growth","cyclical","bank","insurance"):
        try:
            m=build(stock2,profile,facts2,market,benchmark,day,macro=macro,issuer_listings=count)
            value_model(m)
            return dict(m,version=VERSION,share_bridge=sb,sources=m["sources"]+[sb["source"]],fallback_reasons=[])
        except (ValueError,KeyError,TypeError,ZeroDivisionError) as e:errors.append("primary: "+str(e))
    facts2,out=context(stock2,facts2,market,benchmark,day,macro,sb)
    methods=[]
    if profile in ("reit","crypto","brokerage"):methods.append(("specialist",lambda:specialist(out,profile,config,day)))
    if profile in ("general","growth"):methods.append(("FCFF alternative",lambda:operating_model(facts2,out)))
    if profile in ("general","growth","brokerage"):methods.append(("FCFE",lambda:cashflow_model(facts2,out,profile)))
    if profile in ("general","growth","cyclical","bank","insurance","brokerage"):methods.append(("equity",lambda:equity_model(facts2,out,profile)))
    if profile=="reit":methods.append(("DDM",lambda:dividend_model(facts2,out)))
    for name,fn in methods:
        try:
            m=fn()
            if (day-date.fromisoformat(m["period_end"])).days>550:raise ValueError("stale annual basis")
            value_model(m)
            return dict(m,fallback_reasons=errors)
        except (ValueError,KeyError,TypeError,ZeroDivisionError) as e:errors.append(name+": "+str(e))
    raise ValueError("; ".join(errors) or "no defensible model")

def returns(config,price,expected_session,price_date):
    # A scenario return range is useful without calibrated probabilities.
    # Exit prices are distinct from present intrinsic values; distributions
    # are cumulative cash retained, not assumed reinvested.
    q=config.get("return_assumptions") or {}
    result=dict(scenario_probabilities=None,expected_return=None,expected_annualized_return=None,return_status="UNRESOLVED",return_reason="issuer-specific dated forward exit prices and distributions not evidenced")
    if not q.get("verified") or not q.get("sources"):return result
    targets=q.get("exit_prices",{});div=q.get("cash_distributions",{});years=q.get("horizon_years")
    if not number(years) or years<=0 or years>10 or not all(number(targets.get(k)) and targets[k]>=0 and number(div.get(k)) and div[k]>=0 for k in LABELS):raise ValueError("invalid scenario return inputs")
    if not expected_session or price_date!=expected_session or not number(price) or price<=0:return dict(result,return_reason="price not fresh")
    r={k:(targets[k]+div[k])/price-1 for k in LABELS}
    annualized={k:(1+r[k])**(1/years)-1 for k in LABELS}
    result.update(scenario_returns=r,scenario_annualized_returns=annualized,
        annualized_return_range=[min(annualized.values()),max(annualized.values())],
        exit_prices=targets,cash_distributions=div,horizon_years=years,
        return_status="PROVISIONAL_SCENARIO_RANGE",return_sources=q["sources"],
        return_reason="scenario probabilities not evidenced; range only")
    p=q.get("probabilities")
    if not p or not q.get("probability_basis"):return result
    if not all(number(p.get(k)) and 0<=p[k]<=1 for k in LABELS) or abs(sum(p.values())-1)>1e-8:raise ValueError("invalid scenario probabilities")
    expected=sum(p[k]*r[k] for k in LABELS)
    return dict(result,scenario_probabilities=p,expected_return=expected,
        expected_annualized_return=(1+expected)**(1/years)-1,
        return_status="PROVISIONAL_EVIDENCE_INPUT",probability_basis=q["probability_basis"],return_reason=None)
