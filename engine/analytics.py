"""KB v4.1 metrics, peer quality scoring and evidence-gated valuation."""
from collections import defaultdict,Counter
from math import isfinite
from bisect import bisect_left,bisect_right
from statistics import mean
from datetime import date
from .scoring import weighted,TECH,rank
from .valuation import dcf,margin_of_safety
from .incremental import latest_rows
from .normalization import normalize
from .catalysts import triage
from .technical_challenger import ordered,features,score_cohort
PROFILES={
"general":dict(revenue_growth=20,net_income_growth=15,operating_margin=25,roe=20,debt_equity=20),
"growth":dict(revenue_growth=30,net_income_growth=10,operating_margin=25,roe=20,debt_equity=10,fcf_margin=5),
"cyclical":dict(revenue_growth=15,net_income_growth=10,operating_margin=25,roe=20,debt_equity=20,normalized_earnings=10),
"bank":dict(revenue_growth=20,net_income_growth=30,roe=30,credit_quality=20),
"insurance":dict(revenue_growth=20,net_income_growth=25,roe=35,underwriting=20),
"reit":dict(revenue_growth=20,net_income_growth=5,operating_margin=10,roe=10,debt_equity=15,affo_quality=40),
"brokerage":dict(revenue_growth=20,net_income_growth=20,operating_margin=20,roe=25,debt_equity=10,aum_quality=5),
"crypto":dict(revenue_growth=20,net_income_growth=10,operating_margin=25,roe=15,debt_equity=10,crypto_nav_quality=20)}
def profile(r):
    override=r.get("business_model")
    if override in PROFILES:return override
    sic=str(r.get("sic") or "")
    if sic=="6798":return "reit"
    if sic.startswith(("60","61")):return "bank"
    if sic.startswith("63"):return "insurance"
    if sic.startswith(("62","67")):return "brokerage"
    if sic=="3674" or sic.startswith(("10","12","13","14","29","33","35","37","52","53","54","55","56","57","58","59","70")):return "cyclical"
    if sic.startswith(("28","36","38","73")):return "growth"
    return "general" if len(sic)==4 else None
def ratio(a,b):
    return a/b if a is not None and b is not None and b>0 else None
def growth(a,b):return ratio(a-b,b) if a is not None and b is not None and a>=0 else None
ANNUAL_FORMS={"10-K","10-K/A","20-F","20-F/A","40-F","40-F/A"}
METRIC_VERSION="financial-metrics-v2"
REVENUE=["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet","Revenue"]
def fact_series(facts,tags,annual=True,unit="USD",taxonomy=None):
    # A single taxonomy/concept/currency for each series. Never FX-mix.
    candidates=[]
    for tag in tags:
        groups=defaultdict(list)
        for x in facts:
            if x.get("tag")!=tag or x.get("unit")!=unit or x.get("form") not in ANNUAL_FORMS or not finite(x.get("value")):continue
            if taxonomy is not None and x.get("taxonomy")!=taxonomy:continue
            if annual:
                if not x.get("start"):continue
                days=(date.fromisoformat(x["end"])-date.fromisoformat(x["start"])).days+1
                if not 330<=days<=400:continue
            elif x.get("start"):continue
            groups[str(x.get("taxonomy") or "")].append(x)
        for rows in groups.values():
            by_end=defaultdict(list)
            for x in rows:by_end[x["end"]].append(x)
            result={}
            for end,items in by_end.items():
                filed=max(x["filed"] for x in items)
                latest=[x for x in items if x["filed"]==filed]
                if len({(x.get("start"),x["value"]) for x in latest})==1:result[end]=latest[0]["value"]
            if result:candidates.append(result)
    return max(candidates,key=lambda x:(max(x),len(x)),default={})

def annual_basis(facts):
    # Use the most recent complete-year revenue series, not stale USD convenience
    # translations. All ratios use the SAME taxonomy and currency.
    choices=[]
    for taxonomy,unit in sorted({(x.get("taxonomy") or "",x.get("unit") or "") for x in facts if x.get("tag") in REVENUE}):
        if taxonomy not in ("us-gaap","ifrs-full") or len(unit)!=3 or not unit.isalpha() or not unit.isupper():continue
        rev=fact_series(facts,REVENUE,unit=unit,taxonomy=taxonomy)
        if rev:choices.append((taxonomy,unit,rev))
    if not choices:return None
    return max(choices,key=lambda x:(max(x[2]),len(x[2]),x[1]=="USD",x[0],x[1]))

def fundamentals(facts):
    basis=annual_basis(facts)
    if basis is None:return {}
    taxonomy,unit,rev=basis
    dates=sorted(rev);d=dates[-1]
    prev=next((p for p in reversed(dates[:-1]) if 330<=(date.fromisoformat(d)-date.fromisoformat(p)).days<=400),None)
    def series(tags,annual=True):
        return fact_series(facts,tags,annual,unit,taxonomy)
    ni=series(["NetIncomeLoss","ProfitLoss","NetIncomeLossAvailableToCommonStockholdersBasic"])
    op=series(["OperatingIncomeLoss","ProfitLossFromOperatingActivities"])
    eq=series(["StockholdersEquity","EquityAttributableToOwnersOfParent","Equity"],False)
    cfo=series(["NetCashProvidedByUsedInOperatingActivities","CashFlowsFromUsedInOperatingActivities"])
    cap=series(["PaymentsToAcquirePropertyPlantAndEquipment","PurchaseOfPropertyPlantAndEquipment","PurchaseOfPropertyAndEquipment"])
    def balance(tags):return series(tags,False).get(d)
    # Prefer a non-overlapping current/noncurrent bridge. Never add current
    # maturities to a long-term debt total; never infer unreported debt is zero.
    bridges=[]
    if taxonomy=="us-gaap":
        bridges=[
            (balance(["DebtCurrent"]),balance(["LongTermDebtNoncurrent"]),"current_debt_plus_noncurrent"),
            (balance(["LongTermDebt"]),balance(["ShortTermBorrowings"]),"total_long_term_plus_short_term"),
        ]
        current=balance(["LongTermDebtCurrent"]);noncurrent=balance(["LongTermDebtNoncurrent"]);short=balance(["ShortTermBorrowings"])
        if all(v is not None and v>=0 for v in (current,noncurrent,short)):
            bridges.append((current+noncurrent,short,"current_maturities_plus_noncurrent_plus_short_term"))
    elif taxonomy=="ifrs-full":
        bridges=[(balance(["CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings"]),balance(["LongtermBorrowings"]),"ifrs_current_plus_noncurrent")]
    total_debt=None;debt_basis=None
    for a,b,label in bridges:
        if a is not None and b is not None and a>=0 and b>=0:
            total_debt=a+b;debt_basis=label;break
    de=ratio(total_debt,eq.get(d))
    avg=(eq[d]+eq[prev])/2 if d in eq and prev in eq and eq[d]>0 and eq[prev]>0 else None
    ni_growth=ratio(ni[d]-ni[prev],ni[prev]) if d in ni and prev in ni else None
    # Negative/zero base is not a comparable conventional growth percentage.
    # Preserve signed change separately; do not feed it into existing scoring.
    earnings_change=ni[d]-ni[prev] if d in ni and prev in ni else None
    growth_context=("MISSING_COMPARABLE_INCOME" if earnings_change is None else
                    "COMPARABLE" if ni[prev]>0 else "ZERO_BASE" if ni[prev]==0 else
                    "TURNAROUND" if ni[d]>=0 else "LOSS_NARROWED" if ni[d]>ni[prev] else "LOSS_WIDENED" if ni[d]<ni[prev] else "LOSS_UNCHANGED")
    fcf=cfo[d]-cap[d] if d in cfo and d in cap and cap[d]>=0 else None
    # Specialist values are provisional evidence-derived factors, not new KB
    # weights. Normalize cyclical earnings by revenue for peer comparability.
    # Require at least 3 contiguous fiscal years; never call a short sample a cycle.
    history=[]
    for p in reversed(dates):
        if history and not 330<=(date.fromisoformat(history[-1])-date.fromisoformat(p)).days<=400:break
        if p not in ni or rev[p]<=0:break
        history.append(p)
        if len(history)==5:break
    normalized=mean(ni[p]/rev[p] for p in history) if len(history)>=3 else None
    # Credit quality: higher is better (negative nonaccrual/gross receivable).
    nonaccrual=balance(["FinancingReceivableRecordedInvestmentNonaccrualStatus"])
    gross=balance(["FinancingReceivableExcludingAccruedInterestBeforeAllowanceForCreditLoss"])
    credit=-nonaccrual/gross if nonaccrual is not None and gross is not None and gross>0 and 0<=nonaccrual<=gross else None
    # Underwriting margin requires reported underwriting income, not claims-only
    # proxies or consolidated net profit. Both annual inputs must be comparable.
    uw=series(["UnderwritingIncomeLoss"]).get(d)
    premium=series(["PremiumsEarnedNet","PremiumsEarned"]).get(d)
    underwriting=ratio(uw,premium)
    # Non-GAAP AFFO and AUM/crypto factors often require issuer-specific
    # disclosures not in SEC companyfacts. Do not substitute FCF, assets or equity.
    return dict(revenue_growth=growth(rev[d],rev.get(prev)),net_income_growth=ni_growth,
        operating_margin=ratio(op.get(d),rev[d]),roe=ratio(ni.get(d),avg),debt_equity=de,
        fcf_margin=ratio(fcf,rev[d]),normalized_earnings=normalized,credit_quality=credit,
        underwriting=underwriting,affo_quality=None,aum_quality=None,crypto_nav_quality=None,
        period_end=d,prior_period_end=prev,currency=unit,taxonomy=taxonomy,metric_version=METRIC_VERSION,
        debt_basis=debt_basis,total_debt=total_debt,earnings_change=earnings_change,
        earnings_growth_context=growth_context,normalized_earnings_periods=history if normalized is not None else [],
        specialist_basis={"normalized_earnings":"mean_annual_net_margin" if normalized is not None else None,
                          "credit_quality":"negative_nonaccrual_to_gross_receivables" if credit is not None else None,
                          "underwriting":"reported_underwriting_income_to_earned_premiums" if underwriting is not None else None,
                          "affo_quality":"ISSUER_EVIDENCE_REQUIRED","aum_quality":"ISSUER_EVIDENCE_REQUIRED",
                          "crypto_nav_quality":"ISSUER_EVIDENCE_REQUIRED"},
        earnings_context="LOSS" if ni.get(d,0)<0 else "NONNEGATIVE" if d in ni else "UNKNOWN",
        fcf_context="NEGATIVE" if fcf is not None and fcf<0 else "NONNEGATIVE" if fcf is not None else "UNKNOWN")
def technical(rows):
    r=sorted(latest_rows("yahoo_daily",rows).values(),key=lambda x:x["price_date"])
    if len(r)<201 or any(not all(finite(x.get(k)) for k in ("adjusted_close","close","high","low","volume")) or x["adjusted_close"]<=0 or x["close"]<=0 or x["high"]<x["low"] or x["volume"]<0 for x in r[-201:]):return {}
    r=r[-201:]
    p=[x["adjusted_close"] for x in r];last=p[-1]
    changes=[b-a for a,b in zip(p,p[1:])]
    g=mean(max(x,0) for x in changes[:14]);l=mean(max(-x,0) for x in changes[:14])
    for x in changes[14:]:g=(13*g+max(x,0))/14;l=(13*l+max(-x,0))/14
    rsi=100-100/(1+g/l) if l else (100 if g else 50)
    # Adjust OHLC onto the same basis as the close used for momentum.
    tr=[]
    for i,x in enumerate(r[1:],1):
        factor=p[i]/x["close"]
        high=x["high"]*factor;low=x["low"]*factor
        tr.append(max(high-low,abs(high-p[i-1]),abs(low-p[i-1])))
    atr=mean(tr[:14])
    for x in tr[14:]:atr=(13*atr+x)/14
    return dict(price_vs_sma50=last/mean(p[-50:])-1,price_vs_sma200=last/mean(p[-200:])-1,rsi14=rsi,momentum_1m=last/p[-22]-1,momentum_3m=last/p[-64]-1,relative_volume=ratio(r[-1]["volume"],mean(x["volume"] for x in r[-21:-1])),atr14_pct=ratio(atr,last),price=r[-1]["close"],price_date=r[-1]["price_date"])
def finite(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v)
def peer_distribution(values):
    v=sorted(x for x in values if finite(x))
    if not v:return []
    lo,hi=v[int((len(v)-1)*.01)],v[int((len(v)-1)*.99)]
    return [max(lo,min(hi,x)) for x in v]
def percentile_sorted(value,v,reverse=False):
    if not v or not finite(value):return None
    q=max(v[0],min(v[-1],value))
    score=100*(bisect_left(v,q)+bisect_right(v,q))/(2*len(v))
    return 100-score if reverse else score
def percentile(value,values,reverse=False):
    return percentile_sorted(value,peer_distribution(values),reverse)
def valid_curve(points):
    return isinstance(points,(list,tuple)) and len(points)>=2 and all(isinstance(p,(list,tuple)) and len(p)==2 and finite(p[0]) and finite(p[1]) and 0<=p[1]<=100 for p in points) and all(a[0]<b[0] for a,b in zip(points,points[1:]))
def curve(x,points):
    if not finite(x) or not valid_curve(points):return None
    if x<=points[0][0]:return points[0][1]
    for (a,b),(c,d) in zip(points,points[1:]):
        if a<=x<=c:return b+(d-b)*(x-a)/(c-a)
    return points[-1][1]
def screen(s,day):
    from .pipeline import eligible
    stocks=eligible(s)
    for name in ("collect-market","collect-financial"):
        j=s.get("jobs/"+name,{})
        if not j.get("initial_complete"):raise RuntimeError("initial collection not attempted for full universe")
    curves=s.get("approved_technical_curves",{}) or {}
    data=build_metrics(s,stocks)
    score_metrics(data,curves)
    rank(data)
    s.put("screening/"+day.isoformat(),data);s.put("screening/latest",data)
    statuses=dict(Counter(r["status"] for r in data))
    missing_rules=[k for k in ("rsi14","relative_volume","atr14_pct") if not valid_curve(curves.get(k))]
    ranked=statuses.get("scored_provisional",0)
    complete=bool(stocks) and len(data)==len(stocks) and not missing_rules and ranked>0
    s.put("jobs/screen",dict(initial_complete=complete,assessment_complete=len(data)==len(stocks),cycle=day.isoformat(),attempted=len(data),ranked=ranked,statuses=statuses,missing_technical_rules=missing_rules,valid_fundamental=sum(r["fundamental"]["score"] is not None for r in data),valid_technical=sum(r["technical"]["score"] is not None for r in data),decision_ready=False))
    return dict(attempted=len(data),ranked=ranked,statuses=statuses,initial_complete=complete,missing_technical_rules=missing_rules)
def build_metrics(s,stocks):
    data=[]
    for sid,r in stocks.items():
        errors={};f={};t={};ch={};market=[]
        try:
            f=fundamentals(s.get("financial/"+sid,[]))
        except (ValueError,KeyError,TypeError,ZeroDivisionError,RuntimeError,OSError) as exc:
            errors["financial"]=type(exc).__name__
        try:
            market=s.get("market/"+sid,[])
            t=technical(market)
        except (ValueError,KeyError,TypeError,ZeroDivisionError,RuntimeError,OSError) as exc:
            errors["market"]=type(exc).__name__
        try:
            ch=features(ordered(market))
        except (ValueError,KeyError,TypeError,ZeroDivisionError,RuntimeError,OSError) as exc:
            errors["challenger"]=type(exc).__name__
        data.append(dict(stock_id=sid,ticker=r["ticker"],sic=str(r.get("sic") or ""),sector=r.get("sector"),profile=profile(r),fundamental_metrics=f,technical_metrics=t,challenger_features=ch,source_dates={"financial_period":f.get("period_end"),"market_date":t.get("price_date")},data_errors=errors))
    return data
def score_metrics(data,curves):
    groups=defaultdict(list)
    for r in data:
        for k,v in r["fundamental_metrics"].items():
            if finite(v) and k in (PROFILES.get(r["profile"]) or {}):
                for level,g in (("sic4",r["sic"]),("sic2",r["sic"][:2]),("sector",r["sector"])):
                    if g:groups[(level,g,k,r["profile"])].append(v)
    groups={k:peer_distribution(v) for k,v in groups.items()}
    tech_groups={k:peer_distribution([r["technical_metrics"].get(k) for r in data]) for k in TECH}
    for r in data:
        f=r["fundamental_metrics"];t=r["technical_metrics"];comp={}
        weights=PROFILES.get(r["profile"])
        for k in weights or {}:
            if not finite(f.get(k)):continue
            for level,g in (("sic4",r["sic"]),("sic2",r["sic"][:2]),("sector",r["sector"])):
                vals=groups.get((level,g,k,r["profile"]),[])
                if len(vals)>=10:comp[k]=percentile_sorted(f[k],vals,k=="debt_equity");break
        tech={}
        for k in TECH:
            if not finite(t.get(k)):continue
            if k in ("rsi14","relative_volume","atr14_pct"):
                v=curve(t[k],curves.get(k))
                if v is not None:tech[k]=v
            else:
                vals=tech_groups[k]
                if len(vals)>=10:tech[k]=percentile_sorted(t[k],vals)
        fs=weighted(comp,weights) if weights else {"score":None,"confidence":0}
        ts=weighted(tech,TECH,minimum=7,shrink=False)
        F,T=fs["score"],ts["score"]
        r.update(fundamental=fs,technical=ts,weights=weights,fundamental_components=comp,technical_components=tech,core=.8*F+.2*T if F is not None and T is not None else None,tactical=.3*F+.7*T if F is not None and T is not None else None,status="scored_provisional" if F is not None and T is not None else "insufficient_data_or_rules")
        missing_rules=[k for k in ("rsi14","relative_volume","atr14_pct") if not valid_curve(curves.get(k))]
        r["missing_technical_rules"]=missing_rules
        r["fundamental_status"]="PROVISIONAL" if F is not None else "INSUFFICIENT_DATA"
        r["technical_status"]="PROVISIONAL" if T is not None else "MISSING_APPROVED_RULES" if missing_rules and all(finite(t.get(k)) for k in TECH) else "INSUFFICIENT_DATA"
        if F is None:r["status"]="insufficient_fundamental"
        elif T is None:r["status"]="blocked_scoring_rules" if r["technical_status"]=="MISSING_APPROVED_RULES" else "insufficient_technical"
        if r["data_errors"].get("market") or r["data_errors"].get("financial"):r["status"]="collection_read_error";r["core"]=None;r["tactical"]=None
    challenger=score_cohort([dict(stock_id=r["stock_id"],sic=r["sic"],sector=r["sector"],features=r.pop("challenger_features")) for r in data])
    for r in data:r["technical_challenger"]=challenger[r["stock_id"]]
    return data
def value_model(m):
    if not m.get("sources") or not m.get("method") or not m.get("share_basis"):raise ValueError("issuer evidence/ share basis required")
    method=m["method"];out={}
    for label in ("bear","base","bull"):
        x=m["scenarios"][label]
        if method in ("FCFF","FCFE"):
            out[label]=dcf(x["cashflows"],x["discount_rate"],x["terminal_growth"],x["shares"],kind=method,net_debt=x.get("net_debt"))
        elif method=="residual_income":
            b=x["book_value_per_share"];rate=x["cost_equity"];g=x["terminal_growth"];roe=x["sustainable_roe"]
            if b<=0 or rate<=g:raise ValueError("invalid residual income")
            out[label]=b+(roe-rate)*b/(rate-g)
        elif method in ("AFFO","normalized_earnings","EV_SALES","NAV","DDM","SOTP","ETF_NAV"):
            if method=="DDM":
                if x["discount_rate"]<=x["terminal_growth"]:raise ValueError("invalid DDM")
                out[label]=x["next_dividend"]/(x["discount_rate"]-x["terminal_growth"])
            elif method in ("AFFO","normalized_earnings"):out[label]=x["per_share_metric"]*x["multiple"]
            elif method=="EV_SALES":out[label]=(x["revenue"]*x["multiple"]-x["net_debt"])/x["shares"]
            else:out[label]=x["equity_value"]/x["shares"]
        else:raise ValueError("unsupported valuation method")
    if not all(isfinite(v) and v>0 for v in out.values()) or not out["bear"]<=out["base"]<=out["bull"]:raise ValueError("invalid scenario range")
    return out
def analyze(s,day,*,benchmark=None,macro=None):
    if not s.get("jobs/screen",{}).get("initial_complete"):raise RuntimeError("completed screening required")
    rows=s.get("screening/latest",[]);by_id={r["stock_id"]:r for r in rows}
    ids={r["stock_id"] for r in rows if r["core"] is not None}|set(s.get("holdings",[]))|set(s.get("watchlist",[]))
    from .auto_valuation import build,MACRO
    from collections import Counter as Count
    stocks={r["id"]:r for r in s.get("universe",[])}
    stocks.update({r["id"]:r for r in s.get("portfolio_securities",[])})
    issuer_counts=Count(r.get("cik") for r in stocks.values() if r.get("status")=="ELIGIBLE" and r.get("cik"))
    out=[]
    for sid in sorted(ids):
        r=by_id.get(sid,{});m=s.get("valuation_inputs/"+sid,{});price=r.get("technical_metrics",{}).get("price")
        news=s.get("news/"+sid,[])
        a=dict(stock_id=sid,status="BLOCKED",intrinsic_value=None,news=triage(news),news_assessment="headline triage only; source-backed thesis assessment required")
        a["primary_method_candidate"]={"bank":"residual_income","insurance":"residual_income","reit":"AFFO","cyclical":"normalized_earnings","crypto":"NAV","brokerage":"FCFE","growth":"FCFF","general":"FCFF"}.get(r.get("profile"))
        a["valuation_input_status"]="issuer-specific forecast, discount rate, share basis and sources required" if not m else "provided_model"
        try:
            if not m and benchmark is not None:
                stock=stocks.get(sid,{})
                m=build(stock,r.get("profile") or profile(stock),s.get("financial/"+sid,[]),s.get("market/"+sid,[]),benchmark,day,macro=macro or MACRO,issuer_listings=issuer_counts.get(stock.get("cik"),0))
                price=m["price"];a["valuation_input_status"]="automatic_provisional_model"
                a["model_inputs"]=m
            v=value_model(m);a.update(status="PROVISIONAL",method=m["method"],scenarios=v,intrinsic_value=v["base"],sources=m["sources"],margin_of_safety=margin_of_safety(v["base"],price) if price else None,decision_ready=False)
        except (ValueError,KeyError,TypeError,ZeroDivisionError,RuntimeError,OSError) as e:a["reason"]=str(e)[:160]
        out.append(a)
    s.put("valuations/"+day.isoformat(),out);s.put("valuations/latest",out)
    return dict(attempted=len(out),status=dict(Counter(r["status"] for r in out)))
