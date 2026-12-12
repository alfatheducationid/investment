"""Issuer-specific provisional valuation inputs, using reported facts and CAPM.
This is a research model, not an investment recommendation or approved KB policy.
No invented values for missing debt, cash, share basis, or specialist inputs.
"""
from collections import defaultdict,Counter
from datetime import date
from statistics import mean,median,quantiles
from math import isfinite
from .incremental import latest_rows

VERSION="auto-valuation-v1-provisional"
MACRO={"as_of":"2026-12-01","risk_free":.0496,"equity_risk_premium":.0462,
       "source":"https://pages.stern.nyu.edu/adamodar/New_Home_Page/home.htm",
       "basis":"Damodaran US Treasury and implied ERP adjusted payout, 1 Dec 2026"}
def number(x):return isinstance(x,(float,int)) and not isinstance(x,bool) and isfinite(x)
def annual(facts,tag,unit="USD",instant=False):
    grouped=defaultdict(list)
    for x in facts:
        if x.get("taxonomy")!="us-gaap" or x.get("tag")!=tag or x.get("unit")!=unit or x.get("form") not in ("10-K","10-K/A") or not number(x.get("value")):continue
        if instant:
            if x.get("start"):continue
        else:
            if not x.get("start") or not 330<=(date.fromisoformat(x["end"])-date.fromisoformat(x["start"])).days+1<=400:continue
        grouped[x["end"]].append(x)
    out={}
    for end,rows in grouped.items():
        filed=max(x["filed"] for x in rows)
        latest=[x for x in rows if x["filed"]==filed]
        if len({(x.get("start"),x["value"]) for x in latest})==1:out[end]=latest[0]
    return out
def series(facts,tags,unit="USD",instant=False):
    # Select one concept with the widest available annual coverage.
    seq=[annual(facts,t,unit,instant) for t in tags]
    return max(seq,key=len,default={})
def v(s,d):return s[d]["value"]
def beta(rows,benchmark,day):
    # Monthly adjusted-close returns on matching last observed session; no future.
    def monthly(seq):
        m={}
        for x in sorted(latest_rows("yahoo_daily",seq).values(),key=lambda y:y["price_date"]):
            d=x["price_date"];p=x.get("adjusted_close")
            if d[:7]<day.isoformat()[:7] and number(p) and p>0:m[d[:7]]=(d,p)
        return m
    a,b=monthly(rows),monthly(benchmark);months=sorted(set(a)&set(b))
    pair=[]
    for x,y in zip(months,months[1:]):
        if (int(y[:4])*12+int(y[5:7]))-(int(x[:4])*12+int(x[5:7]))!=1:continue
        if a[x][0]!=b[x][0] or a[y][0]!=b[y][0]:continue
        pair.append((a[y][1]/a[x][1]-1,b[y][1]/b[x][1]-1))
    pair=pair[-60:]
    if len(pair)<36:raise ValueError("beta requires 36 matched monthly observations")
    if months[-1] < (day.replace(day=1)).isoformat()[:7] and (day-date.fromisoformat(a[months[-1]][0])).days>70:raise ValueError("stale beta history")
    x,y=zip(*pair);mx,my=mean(x),mean(y);var=sum((z-my)**2 for z in y)
    if var<=0:raise ValueError("zero benchmark variance")
    cov=sum((p-mx)*(q-my) for p,q in pair);b=cov/var
    if not number(b) or b<=0:raise ValueError("nonpositive estimated beta needs analyst review")
    return b,len(pair)
def rates(rows,benchmark,day,macro):
    if not macro.get("source") or not 0<macro["risk_free"]<1 or not 0<macro["equity_risk_premium"]<1:raise ValueError("invalid sourced market assumptions")
    age=(day-date.fromisoformat(macro["as_of"])).days
    if not 0<=age<=45:raise ValueError("macro inputs stale or future dated")
    b,n=beta(rows,benchmark,day)
    return macro["risk_free"]+b*macro["equity_risk_premium"],b,n
def pct(values):
    # Historical low, median, high: scenario proxies, not probabilities.
    return min(values),median(values),max(values)
def aligned_dates(series_list,minimum=3):
    ds=sorted(set.intersection(*(set(x) for x in series_list)))
    if len(ds)<minimum:raise ValueError("insufficient aligned annual financial facts")
    # Use contiguous comparable fiscal years ending at the most recent common date.
    out=[ds[-1]]
    for d in reversed(ds[:-1]):
        if 330<=(date.fromisoformat(out[0])-date.fromisoformat(d)).days<=400:out.insert(0,d)
        else:break
    if len(out)<minimum:raise ValueError("insufficient consecutive fiscal years")
    return out
def evidence(series_map,dates):
    return [dict(metric=k,period=d,tag=rows[d]["tag"],accession=rows[d].get("accession"),filed=rows[d]["filed"],source=rows[d].get("source"),value=rows[d]["value"]) for k,rows in series_map.items() for d in dates if d in rows]
def build(stock,profile,facts,market,benchmark,day,*,macro=MACRO,issuer_listings=1):
    if not facts or not market:raise ValueError("missing financial or market history")
    from .valuation_quality import share_unit_guard
    share_unit_guard(facts)
    if profile not in ("general","growth","cyclical","bank","insurance","brokerage","reit","crypto"):raise ValueError("unresolved business model")
    if profile=="reit":raise ValueError("requires reported AFFO and real estate NAV inputs")
    if profile=="crypto":raise ValueError("requires verified crypto asset NAV and debt bridge")
    if profile=="brokerage":raise ValueError("requires capital/regulatory and distributable cash flow inputs")
    cls=stock.get("classification") or stock.get("metadata",{}).get("security_class")
    forms=stock.get("issuer_evidence",{}).get("recent_forms",[])
    if cls!="common_equity" or issuer_listings!=1 or "10-K" not in forms or any(f in forms for f in ("20-F","40-F")) or len(stock.get("issuer_evidence",{}).get("sec_exchanges",[]))!=1 or stock.get("currency")!="USD":
        raise ValueError("share/ADS or multi-class bridge requires issuer review")
    facts=[x for x in facts if x.get("filed","")<=day.isoformat() and x.get("end","")<=day.isoformat()]
    market=[x for x in latest_rows("yahoo_daily",market).values() if x["price_date"]<day.isoformat()]
    if not market:raise ValueError("no completed market history")
    last=max(market,key=lambda x:x["price_date"])
    if not number(last.get("close")) or last["close"]<=0 or (day-date.fromisoformat(last["price_date"])).days>7:raise ValueError("stale or invalid share price")
    ke,b,n=rates(market,benchmark,day,macro)
    shares=series(facts,["WeightedAverageNumberOfDilutedSharesOutstanding"],"shares")
    ni=series(facts,["NetIncomeLoss"])
    eq=series(facts,["StockholdersEquity"],instant=True)
    if not shares or not ni:raise ValueError("missing diluted shares or net income")
    out=dict(version=VERSION,status="PROVISIONAL",share_basis="issuer diluted common shares; listed-class economic rights and future dilution require review",
             macro=macro,beta=b,beta_months=n,cost_equity=ke,price=last["close"],price_date=last["price_date"],
             sources=[macro["source"],"Yahoo Finance SPY and issuer adjusted-close monthly returns","SEC EDGAR companyfacts (see financial_evidence)"],
             decision_ready=False,scenario_probabilities=None,limitations=["historical scenarios, not management guidance","no automatic investment action","share-class rights, dilution, stock compensation and post-filing changes require analyst review"])
    if profile in ("bank","insurance","cyclical"):
        # Equity model: normalized ROE with a residual-income perpetuity.
        # No industrial FCFF applied to banks/insurers. Cyclical method uses
        # normalized EPS and justified payout from sustainable growth / ROE.
        ds=aligned_dates([shares,ni,eq],4 if profile=="cyclical" else 3)
        d=ds[-1]
        if any(v(shares,z)<=0 or v(eq,z)<=0 for z in ds):raise ValueError("nonpositive equity or shares")
        roe=[v(ni,y)/((v(eq,x)+v(eq,y))/2) for x,y in zip(ds,ds[1:])]
        eps=[v(ni,z)/v(shares,z) for z in ds]
        bv=[v(eq,z)/v(shares,z) for z in ds]
        grows=[y/x-1 for x,y in zip(bv,bv[1:])]
        if min(roe)<=0 or min(eps)<=0:raise ValueError("loss-making equity model requires custom scenario")
        g=max(0,min(median(grows),macro["risk_free"],min(roe),ke*.5))
        scen={}
        for label,r,e in zip(("bear","base","bull"),pct(roe),pct(eps)):
            if profile=="cyclical":
                multiple=(1+g)*(1-g/r)/(ke-g)
                scen[label]={"per_share_metric":e,"multiple":multiple}
            else:scen[label]={"book_value_per_share":bv[-1],"cost_equity":ke,"terminal_growth":g,"sustainable_roe":r}
        out.update(method="normalized_earnings" if profile=="cyclical" else "residual_income",scenarios=scen,financial_evidence=evidence({"shares":shares,"net_income":ni,"equity":eq},ds),period_end=d,
                   assumption_basis={"growth":g,"roe_history":roe,"eps_history":eps,"book_growth_history":grows},
                   limitations=out["limitations"]+["reported equity may include preferred interests; common-equity bridge requires review","historical sample may not span an entire economic cycle"])
    else:
        rev=series(facts,["RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet"])
        cfo=series(facts,["NetCashProvidedByUsedInOperatingActivities"])
        cap=series(facts,["PaymentsToAcquirePropertyPlantAndEquipment"])
        interest=series(facts,["InterestExpense"])
        tax=series(facts,["IncomeTaxExpenseBenefit"])
        long=series(facts,["LongTermDebt"],instant=True)
        short=series(facts,["ShortTermBorrowings"],instant=True)
        cash=series(facts,["CashAndCashEquivalentsAtCarryingValue"],instant=True)
        flows={"revenue":rev,"cfo":cfo,"capex":cap,"interest":interest,"tax":tax,"net_income":ni}
        ds=aligned_dates(list(flows.values()),3)
        d=ds[-1]
        if any(d not in x for x in (shares,long,short,cash)):raise ValueError("missing explicit debt, cash or diluted shares bridge")
        if v(shares,d)<=0 or min(v(long,d),v(short,d),v(cash,d))<0:raise ValueError("invalid capital structure")
        if any(v(rev,z)<=0 or v(cap,z)<0 or v(interest,z)<0 or v(ni,z)+v(tax,z)<=0 or not 0<=v(tax,z)/(v(ni,z)+v(tax,z))<=1 for z in ds):raise ValueError("loss/tax/capex needs custom operating model")
        # CFO includes interest paid under US GAAP. Reported interest expense
        # approximates cash interest: this is an explicit FCFF proxy.
        tax_rates=[v(tax,z)/(v(ni,z)+v(tax,z)) for z in ds]
        margins=[(v(cfo,z)-v(cap,z)+v(interest,z)*(1-t))/(v(rev,z)) for z,t in zip(ds,tax_rates)]
        if min(margins)<=0:raise ValueError("nonpositive historical FCFF proxy requires custom forecasts")
        growth=[v(rev,y)/v(rev,x)-1 for x,y in zip(ds,ds[1:])]
        debt=v(long,d)+v(short,d);net_debt=debt-v(cash,d)
        equity=last["close"]*v(shares,d)
        if debt==0 and v(interest,d)>0:raise ValueError("interest/debt inconsistency")
        kd=v(interest,d)/debt if debt else 0
        if kd>1:raise ValueError("interest/debt inconsistency")
        wacc=(equity*ke+debt*kd*(1-tax_rates[-1]))/(equity+debt)
        if not 0<wacc<1:raise ValueError("invalid estimated WACC")
        terminal=max(0,min(median(growth),macro["risk_free"],wacc*.5))
        scen={}
        for label,g,m in zip(("bear","base","bull"),pct(growth),pct(margins)):
            revenue=v(rev,d);cf=[]
            for year in range(1,6):
                rate=g+(terminal-g)*year/5
                revenue*=1+rate;cf.append(revenue*m)
            scen[label]={"cashflows":cf,"discount_rate":wacc,"terminal_growth":terminal,"shares":v(shares,d),"net_debt":net_debt}
        out.update(method="FCFF",scenarios=scen,period_end=d,
            financial_evidence=evidence({**flows,"shares":shares,"long_debt":long,"short_debt":short,"cash":cash},ds),
            assumption_basis={"growth_history":growth,"fcff_proxy_margin_history":margins,"terminal_growth":terminal,"cost_debt_proxy":kd,"wacc":wacc,"debt":debt,"cash":v(cash,d),"diluted_shares":v(shares,d)},
            limitations=out["limitations"]+["FCFF proxy uses interest expense rather than cash interest; CFO may contain nonoperating flows","debt book value proxy for market debt; annual tax proxy","constant diluted shares in forecast; no forecast of equity issuance"])
    if (day-date.fromisoformat(out["period_end"])).days>550:raise ValueError("stale annual financial basis")
    return out
