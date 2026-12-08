"""KB v4.1 metrics, peer quality scoring and evidence-gated valuation."""
from collections import defaultdict,Counter
from math import isfinite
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
def fact_series(facts,tags,annual=True):
    # Only full-year flow or instant balance-sheet observations; USD only.
    # Never infer TTM from FY or treat YTD as a quarter.
    out={}
    for tag in tags:
        by_end={}
        for x in facts:
            if x["tag"]!=tag or x["unit"]!="USD" or x["form"] not in {"10-K","10-K/A","20-F","20-F/A","40-F","40-F/A"}:continue
            if annual:
                if not x.get("start"):continue
                days=(date.fromisoformat(x["end"])-date.fromisoformat(x["start"])).days
                if not 330<=days<=400:continue
            elif x.get("start"):continue
            k=x["end"];old=by_end.get(k)
            if old is None or x["filed"]>old["filed"]:by_end[k]=x
        if by_end:
            return {k:v["value"] for k,v in by_end.items()}
    return out
def fundamentals(facts):
    rev=fact_series(facts,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet","Revenue"])
    if not rev:return {}
    dates=sorted(rev);d=dates[-1];prev=dates[-2] if len(dates)>1 else None
    ni=fact_series(facts,["NetIncomeLoss","ProfitLoss"])
    op=fact_series(facts,["OperatingIncomeLoss","ProfitLossFromOperatingActivities"])
    eq=fact_series(facts,["StockholdersEquity","Equity"],False)
    cfo=fact_series(facts,["NetCashProvidedByUsedInOperatingActivities","CashFlowsFromUsedInOperatingActivities"])
    cap=fact_series(facts,["PaymentsToAcquirePropertyPlantAndEquipment","PurchaseOfPropertyPlantAndEquipment"])
    debt=fact_series(facts,["LongTermDebt"],False)
    short=fact_series(facts,["ShortTermBorrowings"],False)
    # Debt/equity only if both debt components actually reported.
    de=ratio(debt[d]+short[d],eq.get(d)) if d in debt and d in short else None
    avg=(eq[d]+eq[prev])/2 if d in eq and prev in eq else None
    return dict(revenue_growth=growth(rev[d],rev.get(prev)),net_income_growth=growth(ni.get(d),ni.get(prev)),operating_margin=ratio(op.get(d),rev[d]),roe=ratio(ni.get(d),avg),debt_equity=de,fcf_margin=ratio(cfo[d]-cap[d],rev[d]) if d in cfo and d in cap else None,period_end=d)
def technical(rows):
    r=sorted(latest_rows("yahoo_daily",rows).values(),key=lambda x:x["price_date"])
    if len(r)<201 or any(x.get("adjusted_close") is None for x in r[-201:]):return {}
    r=r[-201:]
    p=[x["adjusted_close"] for x in r];last=p[-1]
    changes=[b-a for a,b in zip(p,p[1:])]
    g=mean(max(x,0) for x in changes[:14]);l=mean(max(-x,0) for x in changes[:14])
    for x in changes[14:]:g=(13*g+max(x,0))/14;l=(13*l+max(-x,0))/14
    rsi=100-100/(1+g/l) if l else (100 if g else 50)
    tr=[max(x["high"]-x["low"],abs(x["high"]-y["close"]),abs(x["low"]-y["close"])) for y,x in zip(r,r[1:])]
    atr=mean(tr[:14])
    for x in tr[14:]:atr=(13*atr+x)/14
    return dict(price_vs_sma50=last/mean(p[-50:])-1,price_vs_sma200=last/mean(p[-200:])-1,rsi14=rsi,momentum_1m=last/p[-22]-1,momentum_3m=last/p[-64]-1,relative_volume=ratio(r[-1]["volume"],mean(x["volume"] for x in r[-21:-1])),atr14_pct=ratio(atr,r[-1]["close"]),price=r[-1]["close"],price_date=r[-1]["price_date"])
def percentile(value,values,reverse=False):
    v=sorted(values);n=len(v)
    lo=v[int((n-1)*.01)];hi=v[int((n-1)*.99)]
    clip=lambda x:max(lo,min(hi,x))
    q=clip(value);a=[clip(x) for x in v]
    score=100*(sum(x<q for x in a)+.5*sum(x==q for x in a))/n
    return 100-score if reverse else score
def curve(x,points):
    if not points or len(points)<2:return None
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
    data=[]; challenger_inputs=[]
    for sid,r in stocks.items():
        f=fundamentals(s.get("financial/"+sid,[]));market=s.get("market/"+sid,[]);t=technical(market)
        challenger_inputs.append(dict(stock_id=sid,sic=r.get("sic"),sector=r.get("sector"),features=features(ordered(market))))
        data.append(dict(stock_id=sid,ticker=r["ticker"],sic=str(r.get("sic") or ""),sector=r.get("sector"),profile=profile(r),fundamental_metrics=f,technical_metrics=t))
    groups=defaultdict(list)
    for r in data:
        for k,v in r["fundamental_metrics"].items():
            if isinstance(v,(int,float)) and isfinite(v):
                for level,g in (("sic4",r["sic"]),("sic2",r["sic"][:2]),("sector",r["sector"])):
                    if g:groups[(level,g,k,r["profile"])].append(v)
    curves=s.get("approved_technical_curves",{})
    for r in data:
        f=r["fundamental_metrics"];t=r["technical_metrics"];comp={}
        weights=PROFILES.get(r["profile"])
        for k in weights or {}:
            if not isinstance(f.get(k),(int,float)):continue
            for level,g in (("sic4",r["sic"]),("sic2",r["sic"][:2]),("sector",r["sector"])):
                vals=groups.get((level,g,k,r["profile"]),[])
                if len(vals)>=10:comp[k]=percentile(f[k],vals,k=="debt_equity");break
        tech={}
        for k in TECH:
            if not isinstance(t.get(k),(int,float)):continue
            if k in ("rsi14","relative_volume","atr14_pct"):
                v=curve(t[k],curves.get(k))
                if v is not None:tech[k]=v
            else:
                vals=[x["technical_metrics"][k] for x in data if isinstance(x["technical_metrics"].get(k),(int,float))]
                if len(vals)>=10:tech[k]=percentile(t[k],vals)
        fs=weighted(comp,weights) if weights else {"score":None,"confidence":0}
        ts=weighted(tech,TECH,minimum=7,shrink=False)
        F,T=fs["score"],ts["score"]
        r.update(fundamental=fs,technical=ts,weights=weights,fundamental_components=comp,technical_components=tech,core=.8*F+.2*T if F is not None and T is not None else None,tactical=.3*F+.7*T if F is not None and T is not None else None,status="scored_provisional" if F is not None and T is not None else "insufficient_data_or_rules")
    challenger=score_cohort(challenger_inputs)
    for r in data:r["technical_challenger"]=challenger[r["stock_id"]]
    rank(data);s.put("screening/"+day.isoformat(),data);s.put("screening/latest",data)
    s.put("jobs/screen",dict(initial_complete=True,cycle=day.isoformat(),attempted=len(data)))
    return dict(attempted=len(data),ranked=sum(r["core"] is not None for r in data))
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
def analyze(s,day):
    if not s.get("jobs/screen",{}).get("initial_complete"):raise RuntimeError("completed screening required")
    rows=s.get("screening/latest",[]);by_id={r["stock_id"]:r for r in rows}
    ids={r["stock_id"] for r in rows if r["core"] is not None}|set(s.get("holdings",[]))|set(s.get("watchlist",[]))
    out=[]
    for sid in sorted(ids):
        r=by_id.get(sid,{});m=s.get("valuation_inputs/"+sid,{});price=r.get("technical_metrics",{}).get("price")
        news=s.get("news/"+sid,[])
        a=dict(stock_id=sid,status="BLOCKED",intrinsic_value=None,news=triage(news),news_assessment="headline triage only; source-backed thesis assessment required")
        a["primary_method_candidate"]={"bank":"residual_income","insurance":"residual_income","reit":"AFFO","cyclical":"normalized_earnings","crypto":"NAV","brokerage":"FCFE","growth":"FCFF","general":"FCFF"}.get(r.get("profile"))
        a["valuation_input_status"]="issuer-specific forecast, discount rate, share basis and sources required" if not m else "provided_model"
        try:
            v=value_model(m);a.update(status="PROVISIONAL",method=m["method"],scenarios=v,intrinsic_value=v["base"],sources=m["sources"],margin_of_safety=margin_of_safety(v["base"],price) if price else None)
        except (ValueError,KeyError,TypeError,ZeroDivisionError) as e:a["reason"]=str(e)[:160]
        out.append(a)
    s.put("valuations/"+day.isoformat(),out);s.put("valuations/latest",out)
    return dict(attempted=len(out),status=dict(Counter(r["status"] for r in out)))
