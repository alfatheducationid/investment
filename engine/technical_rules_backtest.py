"""Read-only stratified study from existing verified archives, not production SCREEN."""
import json,hashlib
from collections import defaultdict
from bisect import bisect_right
from statistics import mean
from . import pipeline
from .supabase_state import SupabaseState
from .technical_challenger import ordered
from .technical_rules_research import evaluate_scores,technical,VERSION
from .technical_backtest import corr,stats
GROUPS=12
PER_GROUP=16
def cohort(s):
    stocks=pipeline.eligible(s)
    groups=defaultdict(list)
    manifests=s.rows("raw_storage_manifest",{"select":"state_key,stock_id,record_count"},order="state_key.asc")
    for m in manifests:
        sid=m["stock_id"];r=stocks.get(sid)
        if r and m["state_key"]=="market/"+sid and m["record_count"]>=700 and len(str(r.get("sic") or ""))==4:
            groups[str(r["sic"])[:2]].append(sid)
    selected=sorted((k for k,v in groups.items() if len(v)>=PER_GROUP),key=lambda k:(-len(groups[k]),k))[:GROUPS]
    return [stocks[sid] for k in selected for sid in sorted(groups[k],key=lambda sid:hashlib.sha256(("technical-rules-v1:"+sid).encode()).hexdigest())[:PER_GROUP]]
def adj_open(x):return x["open"]*x["adjusted_close"]/x["close"]
def evaluate(data,day):
    # Common month-end signal dates from the union of observed sessions.
    months={}
    for d in sorted({d for r in data.values() for d in r["dates"] if d[:7]<day.isoformat()[:7]}):months[d[:7]]=d
    signals=list(months.values())
    if len(signals)<14:raise RuntimeError("insufficient historical months")
    holdout_start=signals[-13]
    models=("candidate","control","equal_weight")
    results={k:defaultdict(list) for k in ("development","holdout")}
    ics={k:defaultdict(list) for k in results};coverage=[];skipped=0
    for signal,next_signal in zip(signals,signals[1:]):
        lookup={};items=[]
        for sid,r in data.items():
            ds=r["dates"];i=bisect_right(ds,signal)-1
            if i<200 or ds[i]!=signal:continue
            f=technical(r["rows"][max(0,i-200):i+1])
            if f:items.append(dict(stock_id=sid,sic=r["sic"],metrics=f));lookup[sid]=(r,i)
        scores=evaluate_scores(items);ids=sorted(scores)
        if len(ids)<20:continue
        # No selection on future availability: rank first; skip a whole paired
        # interval if any included name has missing/unusable execution prices.
        picks={k:sorted(ids,key=lambda sid:(-scores[sid][k],sid))[:max(1,len(ids)//5)] for k in ("candidate","control")}
        picks["equal_weight"]=ids
        forward={}
        for sid in ids:
            r,i=lookup[sid];j=bisect_right(r["dates"],next_signal)
            if i+1>=len(r["rows"]) or j>=len(r["rows"]):break
            buy,sell=r["rows"][i+1],r["rows"][j]
            try:
                a,b=adj_open(buy),adj_open(sell)
                if a<=0 or b<=0:break
                forward[sid]=b/a*(1-.001)/(1+.001)-1
            except (ValueError,KeyError,TypeError,ZeroDivisionError):break
        if len(forward)!=len(ids):skipped+=1;continue
        split="holdout" if signal>=holdout_start else "development"
        coverage.append(dict(signal=signal,split=split,n=len(ids)))
        for k in models:
            results[split][k].append(mean(forward[sid] for sid in picks[k]))
            if k!="equal_weight":
                ic=corr([scores[sid][k] for sid in ids],[forward[sid] for sid in ids])
                if ic is not None:ics[split][k].append(ic)
    summary={}
    for split in results:
        summary[split]={}
        for k in models:
            rr=results[split][k];ic=ics[split][k]
            summary[split][k]=dict(stats(rr),mean_rank_ic=mean(ic) if ic else None)
    return dict(holdout_start=holdout_start,signal_coverage=coverage,skipped_missing_execution=skipped,models=summary)
def main():
    s=SupabaseState("technical-rules-research");day=pipeline.today()
    selected=cohort(s);data={};failed={}
    for r in selected:
        sid=r["id"]
        try:
            rows=[x for x in ordered(s.get("market/"+sid,[])) if x["price_date"]<day.isoformat()]
            if len(rows)<700:raise ValueError("insufficient verified history")
            data[sid]=dict(rows=rows,dates=[x["price_date"] for x in rows],sic=str(r["sic"]))
        except (ValueError,KeyError,RuntimeError,OSError,TypeError) as e:failed[r["ticker"]]=type(e).__name__
    result=dict(status="RESEARCH_ONLY",version=VERSION,selected=len(selected),available=len(data),failed=failed,
      cohort=[dict(ticker=r["ticker"],sic=r["sic"]) for r in selected],limitations=["current listed archive survivors, not historical membership","stratified sample, not full universe","technical-only, not fundamental composite","fixed last 12 calendar signal months holdout; not untouched independent future data","monthly next-open execution and 10bp per side; no liquidity/slippage model"])
    if len(data)<20:raise RuntimeError("insufficient archive cohort")
    result.update(evaluate(data,day))
    print(json.dumps(result,sort_keys=True),flush=True)
    if not result["models"]["holdout"]["candidate"].get("months"):raise RuntimeError("holdout not evaluable")
if __name__=="__main__":main()
