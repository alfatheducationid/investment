"""Flag extreme unit discontinuities; never guess missing share scale."""
from .auto_valuation import number
SHARE_TAGS={"WeightedAverageNumberOfDilutedSharesOutstanding","DilutedWeightedAverageShares","WeightedAverageNumberOfSharesOutstandingBasic","BasicWeightedAverageShares","CommonStockSharesOutstanding","EntityCommonStockSharesOutstanding"}
def share_unit_guard(facts):
    from .valuation_extended import annual_series
    groups=[]
    for tag in sorted(SHARE_TAGS):
        rows=annual_series(facts,[tag],"shares",tag in {"CommonStockSharesOutstanding","EntityCommonStockSharesOutstanding"})
        if rows:groups.append((tag,rows))
    for tag,rows in groups:
        if any(not number(r["value"]) or r["value"]<=0 for r in rows.values()):raise ValueError("SHARE_UNIT_REVIEW: invalid "+tag)
        dates=sorted(rows)
        for a,b in zip(dates,dates[1:]):
            x,y=rows[a]["value"],rows[b]["value"]
            if max(x,y)/min(x,y)>=100:raise ValueError("SHARE_UNIT_REVIEW: "+tag+" "+a+" to "+b)
    for i,(tag,a) in enumerate(groups):
        for other,b in groups[i+1:]:
            for d in set(a)&set(b):
                x,y=a[d]["value"],b[d]["value"]
                if max(x,y)/min(x,y)>=100:raise ValueError("SHARE_UNIT_REVIEW: inconsistent share concepts "+tag+" / "+other+" "+d)
    return {"status":"NO_EXTREME_DISCONTINUITY_DETECTED","concepts_checked":[x[0] for x in groups],"limitation":"not independent certification of unit scale or share rights"}
