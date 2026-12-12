"""Hash-bound compact financial context; only no-deep-research lane may reuse it."""
from datetime import date,timedelta
from functools import lru_cache
from .analytics import profile
from .deep_valuation import historical_context
from .valuation_quality import share_unit_guard
from .change_detection import code_identity

@lru_cache(maxsize=1)
def proof_code():
    return code_identity("financial_evidence.py","deep_valuation.py","valuation_quality.py","valuation_extended.py","auto_valuation.py","normalization.py","analytics.py","change_detection.py","financial.py")

def build(stock,facts,day,sha):
    if not facts:raise ValueError("missing financial history")
    p=profile(stock)
    context=historical_context(stock,p,facts,day)
    quality=None;quality_error=None
    try:quality=share_unit_guard(facts)
    except (ValueError,KeyError,TypeError,ZeroDivisionError) as exc:quality_error=str(exc)
    candidates=[]
    for x in facts:
        for field,offset in (("filed",0),("end",0),("end",551)):
            if offset and x.get("form") not in ("10-K","10-K/A","20-F","20-F/A","40-F","40-F/A"):continue
            try:d=date.fromisoformat(str(x.get(field) or "")[:10])+timedelta(days=offset)
            except (TypeError,ValueError):continue
            if d>day:candidates.append(d.isoformat())
    return dict(code=proof_code(),hash=sha,day=day.isoformat(),profile=p,sic=stock.get("sic"),context=context,
        quality=quality,quality_error=quality_error,next_boundary=min(candidates,default=None))

def usable(proof,m,stock,p,day):
    return bool(proof and m and proof.get("code")==proof_code() and proof.get("hash")==m.get("payload_sha256")
        and proof.get("profile")==p and proof.get("sic")==stock.get("sic") and proof.get("day","9999")<=day.isoformat()
        and (not proof.get("next_boundary") or day.isoformat()<proof["next_boundary"]))
