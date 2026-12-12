"""Refresh one dated source-backed matched USD ERP/Treasury snapshot per run."""
import re,html
from datetime import date,datetime
from .sources import fetch
from .auto_valuation import number
SOURCE="https://pages.stern.nyu.edu/~adamodar/New_Home_Page/home.htm"
def validate(m,day):
    if not isinstance(m,dict) or m.get("verified") is not True or not str(m.get("source","")).startswith("https://") or not m.get("basis"):raise ValueError("verified dated macro input required")
    if not 0<=(day-date.fromisoformat(m["as_of"])).days<=45:raise ValueError("macro snapshot stale or future dated")
    if not all(number(m.get(k)) and 0<m[k]<.25 for k in ("risk_free","equity_risk_premium")):raise ValueError("invalid macro rates")
    return m
def parse_damodaran(raw,day):
    text=re.sub(r"\s+"," ",html.unescape(re.sub(r"<[^>]+>"," ",raw)))
    m=re.search(r"Implied\s+ERP\s+on\s+([A-Za-z]+\s+\d{1,2},\s*\d{4})\s*=\s*([\d.]+)\s*%\s*\(Trailing\s+12\s+month,\s*with\s+adjusted\s+payout\)",text,re.I)
    if not m:raise ValueError("dated adjusted-payout ERP not found")
    d=datetime.strptime(m.group(1),"%B %d, %Y").date()
    block=re.split(r"Implied ERP in previous month",text[m.end():m.end()+1500],maxsplit=1,flags=re.I)[0]
    rf=re.search(r"US\s+treasury\s+rate\s+of\s+([\d.]+)\s*%\s+used\s+as\s+the\s+riskfree\s+rate",block,re.I)
    if not rf:raise ValueError("matched Treasury rate not found")
    return validate(dict(as_of=d.isoformat(),risk_free=float(rf.group(1))/100,equity_risk_premium=float(m.group(2))/100,source=SOURCE,basis="published matched USD Treasury and trailing-12-month adjusted-payout implied ERP",verified=True),day)
def load(s,day):
    cached=s.get("jobs/config/valuation_macro",{}) or {}
    if cached.get("checked_on")!=day.isoformat():
        try:
            m=parse_damodaran(fetch(SOURCE,"Investment research",json_body=False),day)
            s.put("jobs/config/valuation_macro",dict(m,checked_on=day.isoformat()))
            return m
        except (ValueError,RuntimeError,OSError,KeyError,TypeError):pass
    try:return {k:v for k,v in validate(cached,day).items() if k!="checked_on"}
    except (ValueError,KeyError,TypeError):return {}
