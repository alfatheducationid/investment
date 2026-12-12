"""Independent EOD price-level assessment, not intrinsic valuation or a trade.
KB-05 / current master 4.5. Level algorithm is provisional, not an approved strategy.
"""
from statistics import mean
from .incremental import latest_rows
from .market_health import valid
from .analytics import technical

VERSION="technical-levels-v2-provisional"
MAX_LAG_SESSIONS=2

def assess_levels(rows,sessions):
    session=sessions[-1]
    bars={k[0]:v for k,v in latest_rows("yahoo_daily",rows).items() if k[0]<=session}
    result=dict(version=VERSION,status="MISSING",expected_session=session,price=None,price_date=None,
        support=None,resistance=None,entry_reference=None,profit_target=None,invalidation=None,
        price_lag_sessions=None,price_freshness="MISSING",current_entry_usable=False,
        risk_reward=None,trend="INSUFFICIENT_DATA",momentum="INSUFFICIENT_DATA",decision_ready=False,
        setup_rules_approved=False,method="prior_60_session_observed_pivots_2_each_side",
        note="Observed price structure, not intrinsic value or expected future price.")
    if not bars:return result
    last=bars[max(bars)]
    result.update(price=last.get("close"),price_date=last["price_date"])
    # Freshness is measured in completed exchange sessions, not calendar days.
    # A tolerated lag supports dated research, never a current executable entry.
    if last["price_date"] not in sessions:
        return dict(result,status="INVALID_PRICE",reason="bar date is not an exchange session")
    lag=len(sessions)-1-sessions.index(last["price_date"])
    result.update(price_lag_sessions=lag,price_freshness="FRESH" if lag==0 else "TOLERATED_LAG" if lag<=MAX_LAG_SESSIONS else "STALE")
    if lag>MAX_LAG_SESSIONS:
        return dict(result,status="STALE_PRICE",reason="price more than two completed sessions behind")
    sessions=sessions[:len(sessions)-lag] if lag else sessions
    result["level_as_of"]=last["price_date"]
    if lag:result["note"]="Dated observed price structure; refresh latest quote before any entry assessment."
    if not valid(last):return dict(result,status="INVALID_PRICE")
    # Use validated contiguous sessions only, adjusted OHLC rescaled to the
    # current listed-share price basis. No missing bars or synthetic levels.
    n=0
    for d in reversed(sessions):
        if d not in bars or not valid(bars[d]):break
        n+=1
        if n==252:break
    seq=[bars[d] for d in sessions[-n:]] if n else []
    result["contiguous_sessions"]=n
    price=last["close"]
    scale=price/last["adjusted_close"]
    closes=[x["adjusted_close"]*scale for x in seq]
    for p in (20,50,200):
        if n>=p:result["sma"+str(p)]=mean(closes[-p:])
    for p in (20,50):
        if n>=p:
            e=mean(closes[:p])
            for x in closes[p:]:e+=(x-e)*2/(p+1)
            result["ema"+str(p)]=e
    if n>=200:
        a,b=result["sma50"],result["sma200"]
        result["trend"]="BULLISH" if price>a>b else "BEARISH" if price<a<b else "NEUTRAL"
    if n>=201:
        t=technical(seq)
        result["indicators"]=t
        r=t.get("rsi14")
        if r is not None:
            result["momentum"]="OVERSOLD" if r<30 else "WEAK" if r<50 else "POSITIVE" if r<=70 else "STRONG_POTENTIALLY_OVERBOUGHT"
    if n>=252:
        result["high_52w"]=max(x["high"]*x["adjusted_close"]/x["close"]*scale for x in seq)
        result["low_52w"]=min(x["low"]*x["adjusted_close"]/x["close"]*scale for x in seq)
    if n<61:return dict(result,status="INSUFFICIENT_HISTORY",reason="61 contiguous validated sessions required for prior 60-session levels")
    prev=seq[-61:-1]
    high=[x["high"]*x["adjusted_close"]/x["close"]*scale for x in prev]
    low=[x["low"]*x["adjusted_close"]/x["close"]*scale for x in prev]
    lows=[(low[i],prev[i]["price_date"]) for i in range(2,len(prev)-2) if low[i]<min(low[i-2:i]+low[i+1:i+3]) and low[i]<price]
    highs=[(high[i],prev[i]["price_date"]) for i in range(2,len(prev)-2) if high[i]>max(high[i-2:i]+high[i+1:i+3]) and high[i]>price]
    support=max(lows,default=None);resistance=min(highs,default=None)
    if support:result.update(support=support[0],support_date=support[1],invalidation=support[0])
    if resistance:result.update(resistance=resistance[0],resistance_date=resistance[1],profit_target=resistance[0])
    result["entry_reference"]=price
    if not support or not resistance:return dict(result,status="LEVELS_INCOMPLETE",reason="no confirmed historical pivot on one or both sides of price")
    result.update(status="PROVISIONAL_LEVELS",risk_reward=(resistance[0]-price)/(price-support[0]),
        upside_to_resistance=resistance[0]/price-1,downside_to_support=support[0]/price-1,
        horizon="tactical under three calendar months; no time-to-target forecast")
    return result
