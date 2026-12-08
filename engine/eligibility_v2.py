"""Universe admission based on listing type, not financial coverage.
Exchange directory is primary listing evidence; SEC is issuer corroboration.
No prior classification is used to decide admission.
"""
import re
from .universe import TARGET,alias,explicit_class
VERSION="eligibility-v2.0"
NON_EQUITY={"etf","warrant","rights","preferred","debt","etn","fund","trust"}
def has(pattern,name):return bool(re.search(pattern,name,re.I))
def normalized(name):return re.sub(r"[^a-z0-9]","",str(name or "").lower())
def classify(r,e=None):
    e=e or {};name=r.get("company_name") or "";t=r["ticker"];sic=str(e.get("sic") or "")
    cls,_=explicit_class(name,r.get("etf_flag"))
    adr=has(r"\b(?:american depositary|american depository|ads|adss|adr|adrs)\b",name)
    partnership=has(r"\b(?:common units?|limited partnership units?|limited partner interests|limited partnership interests)\b",name)
    common=has(r"\b(?:common stocks?|common shares?|ordinary shares?|ordinary stocks?|common equity|new york registry shares?|class [a-z0-9]+ (?:subordinate voting |limited voting |voting |non-voting )?shares?)\b",name)
    if r["kind"]!="listing":return "UNRESOLVED",cls,"absent from current directory"
    if r["exchange"] not in TARGET:return "EXCLUDED",cls,"outside approved exchange scope"
    if r.get("identity_changed") or r.get("state")=="identity_review" or str(r.get("sec_match","")).startswith("ambiguous"):return "UNRESOLVED",cls,"ambiguous security identity"
    if cls in NON_EQUITY:return "EXCLUDED",cls,"explicit non-equity security: "+cls
    if has(r"\b(?:preferred|preference|pfd|prd)\b",name):return "EXCLUDED","preferred","explicit preferred instrument"
    if cls=="unit" and not (adr or partnership):return "EXCLUDED",cls,"bundled unit"
    if sic in {"6722","6726"} or e.get("entity_type")=="investment" or has(r"\b(?:fund(?:,?\s+inc\.?|\s+common|\s+shares|\s+of beneficial interest)|closed.end fund|income trust|municipal fund|bond fund|investment fund|income fund)\b",name):return "EXCLUDED","fund","fund or investment company"
    if sic=="6770":return "EXCLUDED","shell","SEC SIC 6770 blank check"
    if cls=="spac_candidate":return "UNRESOLVED",cls,"SPAC operating status needs evidence"
    if "$" in t:return "UNRESOLVED",cls,"preferred-style symbol requires class evidence"
    sec_exact=any(alias(x)==alias(t) for x in e.get("tickers",[]))
    sec_match=r.get("sec_match") in {"exact_ticker_exchange","exact_ticker_exchange_unconfirmed","unique_punctuation_alias"}
    if r.get("sec_cik") and e and not sec_exact:return "UNRESOLVED",cls,"SEC issuer ticker conflict"
    # The Nasdaq Trader listing establishes exchange; a coarser SEC exchange
    # label is not a reason to reject a unique exact issuer/ticker crosswalk.
    if adr or partnership or common or cls in {"common_equity","adr_equity"}:
        return "ELIGIBLE","adr_equity" if adr else "partnership_equity" if partnership else "reit_equity" if sic=="6798" else "common_equity","explicit listed equity; financial coverage assessed separately"
    # Bare issuer name alone is insufficient. Require SEC corroboration, valid
    # operating SIC and exact normalized issuer name, with no non-equity markers.
    operating=bool(re.fullmatch(r"\d{4}",sic) and sic not in {"0000","6770","6722","6726"})
    if sec_match and sec_exact and operating and normalized(name) and normalized(name)==normalized(r.get("sec_name")):
        return "ELIGIBLE","reit_equity" if sic=="6798" else "common_equity","listing and SEC issuer identity corroborate equity; no explicit non-equity marker"
    return "UNRESOLVED",cls,"security type or issuer identity needs evidence"
