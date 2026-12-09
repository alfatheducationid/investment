"""Frozen seven-indicator candidate; research only, never writes ranking/config."""
from collections import defaultdict
from .analytics import technical,curve,peer_distribution,percentile_sorted,finite
from .scoring import TECH,weighted
VERSION="baseline-seven-v1-candidate"
RSI=[(0,0),(20,20),(30,40),(40,60),(50,80),(60,100),(70,85),(80,50),(90,20),(100,0)]
RVOL=[(0,0),(.5,30),(1,70),(1.5,100),(2,100),(3,80),(4,60),(5,40)]
ATR_PERCENTILE=[(0,30),(10,50),(25,80),(40,100),(50,100),(60,90),(75,60),(90,30),(100,0)]
MONOTONIC=("price_vs_sma50","price_vs_sma200","momentum_1m","momentum_3m")
def peer_keys(item):
    sic=str(item.get("sic") or "")
    return [k for k in (("sic4",sic if len(sic)==4 else ""),("sic2",sic[:2] if len(sic)>=2 else ""),("sector",item.get("sector"))) if k[1]]
def evaluate_scores(items):
    # Cross-section is one signal date. ATR percentile within comparable peers.
    # The 65%-weight control is rescaled to 100 ONLY for research comparison.
    valid=[x for x in items if all(finite(x.get("metrics",{}).get(k)) for k in TECH)]
    cols={k:peer_distribution([x["metrics"][k] for x in valid]) for k in MONOTONIC}
    atr=defaultdict(list)
    for x in valid:
        for k in peer_keys(x):atr[k].append(x["metrics"]["atr14_pct"])
    atr={k:peer_distribution(v) for k,v in atr.items()}
    out={}
    if len(valid)<10:return out
    for x in valid:
        f=x["metrics"];c={k:percentile_sorted(f[k],cols[k]) for k in MONOTONIC}
        c["rsi14"]=curve(f["rsi14"],RSI);c["relative_volume"]=curve(f["relative_volume"],RVOL)
        chosen=None
        for k in peer_keys(x):
            if len(atr.get(k,[]))>=10:
                c["atr14_pct"]=curve(percentile_sorted(f["atr14_pct"],atr[k]),ATR_PERCENTILE)
                chosen=k;break
        score=weighted(c,TECH,minimum=7,shrink=False)["score"]
        if score is not None:
            control=sum(c[k]*TECH[k] for k in MONOTONIC)/sum(TECH[k] for k in MONOTONIC)
            out[x["stock_id"]]=dict(candidate=score,control=control,components=c,atr_peer=chosen)
    return out
