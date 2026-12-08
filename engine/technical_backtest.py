"""Exploratory fixed-cohort walk-forward study; not an unbiased historical universe."""
import json,math
from bisect import bisect_right
from datetime import date
from collections import defaultdict
from statistics import mean,stdev
from .sources import yahoo_chart,sec_tickers
from .market import normalize_chart
from .technical_challenger import ordered,features,score_cohort
from .history_policy import years_before
from .pipeline import today,submissions
# Fixed public technology cohort, predeclared before reading returns. Survivorship
# and sector selection bias remain. Do not use for a production promotion.
COHORT=("AAPL","MSFT","NVDA","AMD","INTC","AVGO","QCOM","TXN","MU","ADI","AMAT","LRCX","KLAC","MRVL","MCHP","ON","NXPI","TER","CSCO","ANET")
HORIZONS={ "1M":21,"3M":63,"6M":126,"12M":252 }
def corr(a,b):
    def ranks(v):
        return [sum(w<x for w in v)+.5*sum(w==x for w in v) for x in v]
    x,y=ranks(a),ranks(b);mx,my=mean(x),mean(y)
    den=math.sqrt(sum((v-mx)**2 for v in x)*sum((v-my)**2 for v in y))
    return sum((v-mx)*(w-my) for v,w in zip(x,y))/den if den else None
def stats(rs):
    if not rs:return {}
    equity=peak=1;dd=0
    for r in rs:
        equity*=1+r;peak=max(peak,equity);dd=min(dd,equity/peak-1)
    return dict(months=len(rs),cagr=equity**(12/len(rs))-1,max_drawdown_month_end=dd,sharpe_zero_rf=mean(rs)/stdev(rs)*math.sqrt(12) if len(rs)>1 and stdev(rs)>0 else None,total_return=equity-1)
def evaluate(data):
    # Common dates; rebalance at first next-session adjusted open after each
    # month-end signal. Never select tickers based on future return availability.
    calendars=[set(x["price_date"] for x in r["rows"]) for r in data.values()]
    dates=sorted(set.intersection(*calendars)) if calendars else []
    months={}
    for d in dates:months[d[:7]]=d
    signals=list(months.values());results={k:defaultdict(list) for k in ("challenger","baseline_proxy","equal_weight")}
    curve_returns={k:[] for k in results};observations=[]
    for n,day in enumerate(signals[:-1]):
        candidates=[];lookup={}
        for sid,r in data.items():
            bars=r["rows"];ds=r["dates"];i=bisect_right(ds,day)-1
            if i<219 or i+1>=len(bars):continue
            f=features(bars[max(0,i-251):i+1])
            if f:candidates.append(dict(stock_id=sid,sic=r.get("sic"),sector=r.get("sector"),features=f));lookup[sid]=(bars,i)
        scores=score_cohort(candidates)
        ids=[k for k,v in scores.items() if v["challenger"]["score"] is not None and v["baseline_proxy"]["score"] is not None]
        if len(ids)<10:continue
        picks={k:sorted(ids,key=lambda sid:(-scores[sid][k]["score"],sid))[:max(1,len(ids)//5)] for k in ("challenger","baseline_proxy")}
        picks["equal_weight"]=ids
        for name,h in HORIZONS.items():
            forward={}
            for sid in ids:
                bars,i=lookup[sid]
                if i+1+h>=len(bars):continue
                entry=bars[i+1];exit=bars[i+1+h]
                buy=entry["open"]*entry["adjusted_close"]/entry["close"]
                sell=exit["open"]*exit["adjusted_close"]/exit["close"]
                forward[sid]=sell/buy-1
            # Require the entire common signal cohort to have complete horizon.
            if len(forward)!=len(ids):continue
            for k,chosen in picks.items():
                ret=mean(forward[sid] for sid in chosen)
                ic=corr([scores[sid][k]["score"] for sid in ids],[forward[sid] for sid in ids]) if k!="equal_weight" else None
                results[k][name].append(dict(date=day,return_=ret,ic=ic))
        nextday=signals[n+1]
        for k,chosen in picks.items():
            rr=[]
            for sid in chosen:
                bars,i=lookup[sid];j=bisect_right(data[sid]["dates"],nextday)
                if j>=len(bars):break
                a,b=bars[i+1],bars[j]
                buy=a["open"]*a["adjusted_close"]/a["close"];sell=b["open"]*b["adjusted_close"]/b["close"]
                # 10bp per side hypothetical costs, each monthly rebalance.
                rr.append(sell/buy*(1-.001)/(1+.001)-1)
            if len(rr)==len(chosen):curve_returns[k].append(mean(rr))
        observations.append(day)
    summary={}
    for k in results:
        summary[k]={"monthly_portfolio":stats(curve_returns[k]),"forward":{}}
        for h,items in results[k].items():
            ic=[v["ic"] for v in items if v["ic"] is not None]
            summary[k]["forward"][h]=dict(observations=len(items),mean_return=mean(v["return_"] for v in items),mean_rank_ic=mean(ic) if ic else None)
    return dict(signal_months=len(observations),first_signal=observations[0] if observations else None,last_signal=observations[-1] if observations else None,models=summary)
def main():
    day=today();sec={x["ticker"]:x for x in sec_tickers()}
    data={};failed={}
    for t in COHORT:
        try:
            cik=sec[t]["cik"];sic=str(submissions(cik).get("sic") or "")
            p,url=yahoo_chart(t,5);m=normalize_chart(p,t,url,years_before(day,5).isoformat())
            rows=[x for x in ordered(m["rows"]) if x["price_date"]<day.isoformat()]
            if len(rows)<220 or m["currency"]!="USD":raise ValueError("insufficient data")
            # Coarse predefined technology cohort only, not approved sector mapping.
            data[t]=dict(rows=rows,dates=[x["price_date"] for x in rows],sic=sic,sector="technology_research_cohort")
        except (ValueError,RuntimeError,KeyError,OSError) as e:failed[t]=str(e)[:120]
    result=dict(status="EXPLORATORY_NOT_PRODUCTION",requested=len(COHORT),available=len(data),failed=failed,cohort=sorted(data),limitations=["fixed current-survivor technology cohort; not point-in-time universe","baseline proxy uses proposed curves, not approved baseline","five-year input window includes warmup; no historical fundamental composite","monthly drawdown understates intramonth loss","no independent holdout; overlapping longer forward horizons"])
    if len(data)>=10:result.update(evaluate(data))
    else:result["status"]="BLOCKED_INSUFFICIENT_COHORT"
    print(json.dumps(result,sort_keys=True),flush=True)
    if result["status"].startswith("BLOCKED") or not result.get("signal_months"):raise RuntimeError("backtest not evaluable")
if __name__=="__main__":main()
