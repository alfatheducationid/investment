"""Research-only technical challenger v2.0. Never changes approved baseline ranks."""
from statistics import mean
from math import isfinite
from bisect import bisect_left,bisect_right
from collections import defaultdict
from .incremental import latest_rows
from .scoring import weighted

WEIGHTS=dict(price_vs_sma50=5,price_vs_sma200=5,ma_alignment=15,sma50_slope=5,sma200_slope=5,rsi14=10,momentum_1m=10,momentum_3m=15,volume_price=10,ema20_distance=10,atr14_pct=10)
BASE_WEIGHTS=dict(price_vs_sma50=15,price_vs_sma200=20,rsi14=15,momentum_1m=15,momentum_3m=15,relative_volume=10,atr14_pct=10)
ALIGN={"esm":100,"sem":75,"sme":50,"ems":50,"mes":25,"mse":0}
RSI=[(0,0),(20,20),(30,40),(40,60),(50,80),(60,100),(70,85),(80,50),(90,20),(100,0)]
RVOL=[(0,0),(.5,30),(1,70),(1.5,100),(2,100),(3,80),(4,60),(5,40)]
ATR=[(0,30),(10,50),(25,80),(40,100),(50,100),(60,90),(75,60),(90,30),(100,0)]
# Research parameters, explicitly not previously approved production thresholds.
DIST=[(-4,0),(-2,30),(-1,75),(0,100),(.5,100),(1,85),(2,45),(3,10),(4,0)]
def curve(x,points):
    if x<=points[0][0]:return points[0][1]
    for (a,b),(c,d) in zip(points,points[1:]):
        if a<=x<=c:return b+(d-b)*(x-a)/(c-a)
    return points[-1][1]
def distribution(vs):
    vs=sorted(vs)
    if not vs:return []
    lo,hi=vs[int((len(vs)-1)*.01)],vs[int((len(vs)-1)*.99)]
    return [max(lo,min(hi,v)) for v in vs]
def percentile_sorted(x,vs):
    if not vs:return None
    q=max(vs[0],min(vs[-1],x))
    return 100*(bisect_left(vs,q)+bisect_right(vs,q))/(2*len(vs))
def percentile(x,vs):return percentile_sorted(x,distribution(vs))
def ordered(rows):
    return sorted(latest_rows("yahoo_daily",rows).values(),key=lambda x:x["price_date"])
def features(rows):
    r=rows[-252:]
    if len(r)<220:return {}
    if any(not all(isinstance(x.get(k),(int,float)) and isfinite(x[k]) for k in ("adjusted_close","close","high","low","volume")) or x["adjusted_close"]<=0 or x["close"]<=0 or x["high"]<x["low"] or x["volume"]<0 for x in r):return {}
    p=[x["adjusted_close"] for x in r];last=p[-1]
    sma=lambda n,lag=0:mean(p[len(p)-lag-n:len(p)-lag])
    s,m=sma(50),sma(200)
    ema=mean(p[:20])
    for v in p[20:]:ema=2/21*v+19/21*ema
    vals={"e":ema,"s":s,"m":m}
    alignment=50 if len(set(vals.values()))<3 else ALIGN["".join(sorted(vals,key=vals.get,reverse=True))]
    changes=[b-a for a,b in zip(p,p[1:])]
    g=mean(max(x,0) for x in changes[:14]);l=mean(max(-x,0) for x in changes[:14])
    for x in changes[14:]:g=(13*g+max(x,0))/14;l=(13*l+max(-x,0))/14
    rsi=100-100/(1+g/l) if l else (100 if g else 50)
    # Convert OHLC to the same corporate-action adjusted basis as close.
    tr=[]
    for i,x in enumerate(r[1:],1):
        factor=p[i]/x["close"];h=x["high"]*factor;low=x["low"]*factor
        tr.append(max(h-low,abs(h-p[i-1]),abs(low-p[i-1])))
    atr=mean(tr[:14])
    for x in tr[14:]:atr=(13*atr+x)/14
    vol=mean(x["volume"] for x in r[-21:-1])
    if atr<=0 or vol<=0:return {}
    rv=r[-1]["volume"]/vol
    ret=last/p[-2]-1
    # Signed movement measured in ATR units, scaled by volume participation.
    # Negative high-volume moves score lower; quiet pullbacks are not rewarded
    # as a buy signal in isolation. Saturate to reduce extreme-event leverage.
    pressure=max(-3,min(3,(last-p[-2])/atr))*min(rv,3)
    return dict(price_vs_sma50=last/s-1,price_vs_sma200=last/m-1,ma_alignment=alignment,
        sma50_slope=s/sma(50,20)-1,sma200_slope=m/sma(200,20)-1,rsi14=rsi,
        momentum_1m=last/p[-22]-1,momentum_3m=last/p[-64]-1,
        relative_volume=rv,volume_price=pressure,ema20_distance=(last-ema)/atr,atr14_pct=atr/last,
        ema20=ema,sma50=s,sma200=m,price_change_pct=ret*100,as_of=r[-1]["price_date"])
def score_cohort(items):
    # Same-date peer cross section, minimum ten; no fallback to arbitrary 50.
    # ATR uses SIC4 -> SIC2 -> sector; remaining continuous trend metrics
    # use the same cross-section as current baseline implementation.
    valid=[x for x in items if x.get("features")]
    atr_groups=defaultdict(list)
    for x in valid:
        f=x["features"];sic=str(x.get("sic") or "")
        for k,v in (("sic4",sic),("sic2",sic[:2]),("sector",x.get("sector"))):
            if v:atr_groups[(k,v)].append(f["atr14_pct"])
    cols={k:[x["features"][k] for x in valid] for k in ("price_vs_sma50","price_vs_sma200","sma50_slope","sma200_slope","momentum_1m","momentum_3m","volume_price")}
    cols={k:distribution(v) for k,v in cols.items()}
    atr_groups={k:distribution(v) for k,v in atr_groups.items()}
    result={}
    for x in items:
        f=x.get("features") or {};base={};ch={}
        if f and len(valid)>=10:
            for k,vs in cols.items():
                ch[k]=percentile_sorted(f[k],vs)
                if k in BASE_WEIGHTS:base[k]=ch[k]
            ch["ma_alignment"]=f["ma_alignment"]
            ch["rsi14"]=base["rsi14"]=curve(f["rsi14"],RSI)
            base["relative_volume"]=curve(f["relative_volume"],RVOL)
            ch["ema20_distance"]=curve(f["ema20_distance"],DIST)
            sic=str(x.get("sic") or "")
            for k,v in (("sic4",sic),("sic2",sic[:2]),("sector",x.get("sector"))):
                peers=atr_groups.get((k,v),[])
                if len(peers)>=10:
                    ch["atr14_pct"]=base["atr14_pct"]=curve(percentile_sorted(f["atr14_pct"],peers),ATR);break
        result[x["stock_id"]]=dict(version="technical-v2-challenger",status="RESEARCH_ONLY",
             features=f,challenger=weighted(ch,WEIGHTS,minimum=len(WEIGHTS),shrink=False),
             baseline_proxy=weighted(base,BASE_WEIGHTS,minimum=len(BASE_WEIGHTS),shrink=False),
             components=ch,baseline_components=base)
    return result
