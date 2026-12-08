"""Normalize provider daily bars without replacing unknown values by zero."""
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from math import isfinite

def number(v):
    return v if isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v) else None

def normalize_chart(payload, ticker, source, start_date=None, asof=None):
    chart=payload.get("chart") or {}
    if chart.get("error") or len(chart.get("result") or [])!=1:
        raise ValueError("Yahoo response has no unique result")
    data=chart["result"][0]
    meta=data["meta"]
    if meta.get("symbol","").upper()!=ticker.upper():
        raise ValueError("Yahoo symbol mismatch")
    zone=ZoneInfo(meta["exchangeTimezoneName"])
    fetched=asof or datetime.now(timezone.utc).isoformat()
    def day(ts):
        return datetime.fromtimestamp(ts,zone).date().isoformat()
    events=data.get("events") or {}
    dividends={}
    for item in (events.get("dividends") or {}).values():
        d=day(item["date"])
        value=number(item.get("amount"))
        if value is None or value<0:
            raise ValueError("invalid dividend event")
        dividends[d]=dividends.get(d,0)+value
    splits={}
    for item in (events.get("splits") or {}).values():
        d=day(item["date"])
        n,den=number(item.get("numerator")),number(item.get("denominator"))
        if n is None or den is None or n<=0 or den<=0:
            raise ValueError("invalid split event")
        splits[d]=splits.get(d,1)*n/den
    timestamps=data.get("timestamp") or []
    quote=data["indicators"]["quote"][0]
    adj=(data["indicators"].get("adjclose") or [{}])[0].get("adjclose") or [None]*len(timestamps)
    if len(adj)!=len(timestamps) or any(len(quote.get(k,[]))!=len(timestamps) for k in ("open","high","low","close","volume")):
        raise ValueError("misaligned daily bars")
    rows=[]
    gaps=[]
    for i,ts in enumerate(timestamps):
        d=day(ts)
        if start_date and d<start_date:
            continue
        values={k:number(quote[k][i]) for k in ("open","high","low","close","volume")}
        o,h,l,c,v=(values[k] for k in ("open","high","low","close","volume"))
        if any(x is None for x in (o,h,l,c,v)) or min(o,h,l,c)<=0 or v<0 or h<max(o,l,c) or l>min(o,h,c):
            gaps.append(d)
            continue
        ac=number(adj[i])
        rows.append(dict(price_date=d,**values,adjusted_close=ac if ac is not None and ac>0 else None,
                         dividends=dividends.get(d,0),split_factor=splits.get(d,1),
                         source=source,fetched_at=fetched))
    if not rows or len({r["price_date"] for r in rows})!=len(rows):
        raise ValueError("empty or duplicated normalized bars")
    rows.sort(key=lambda r:r["price_date"])
    return dict(rows=rows,gap_dates=gaps,currency=meta.get("currency"),
                symbol=ticker,source=source,adjusted_close_missing=sum(r["adjusted_close"] is None for r in rows),
                adjustment_basis="provider OHLC; adjusted_close includes provider dividend/split adjustments; no additional adjustment applied")
