"""Replay KB v1.2 stored component percentiles, not raw financial screening."""
from math import isfinite

TECH = dict(price_vs_sma50=15, price_vs_sma200=20, rsi14=15,
            momentum_1m=15, momentum_3m=15, relative_volume=10, atr14_pct=10)

def weighted(components, weights, minimum=3, shrink=True):
    if not weights or sum(weights.values()) != 100 or any(w <= 0 for w in weights.values()):
        raise ValueError("invalid profile weights")
    valid = {k: float(components[k]) for k in weights
             if isinstance(components.get(k), (int, float))
             and not isinstance(components[k], bool)
             and isfinite(components[k]) and 0 <= components[k] <= 100}
    coverage = sum(weights[k] for k in valid) / 100
    raw = sum(valid[k]*weights[k] for k in valid)/(coverage*100) if coverage else None
    score = None if len(valid) < minimum else (50+(raw-50)*coverage if shrink else raw)
    return dict(score=score, raw=raw, confidence=coverage, missing=sorted(set(weights)-set(valid)))

def score_row(row):
    fm = row.get("fundamental_metrics") or {}
    tm = row.get("technical_metrics") or {}
    model = fm.get("scoring_v4") or {}
    weights = model.get("weights")
    result = dict(stock_id=row["stock_id"], status="unresolved", core=None, tactical=None)
    if row.get("status") != "scored_provisional":
        return dict(result, reason="existing status: "+str(row.get("status")))
    if not weights:
        return dict(result, reason="missing stored profile weights")
    f = weighted(fm.get("component_scores") or {}, weights)
    t = weighted(tm.get("component_scores") or {}, TECH, minimum=7, shrink=False)
    result.update(fundamental=f, technical=t, profile=model.get("profile"))
    if f["score"] is None or t["score"] is None:
        return dict(result, reason="insufficient valid components")
    result.update(status="scored_provisional", core=.8*f["score"]+.2*t["score"],
                  tactical=.3*f["score"]+.7*t["score"])
    return result

def rank(rows):
    valid = [r for r in rows if r["core"] is not None and r["tactical"] is not None]
    for field in ("core", "tactical"):
        for n, row in enumerate(sorted(valid, key=lambda r:(-r[field], r["stock_id"])), 1):
            row[field+"_rank"] = n
    return rows
