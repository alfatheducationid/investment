"""Universe admission based on listing type, not financial coverage.
Exchange directory is primary listing evidence; SEC is issuer corroboration.
No prior classification is used to decide admission.
"""
import re
from .universe import TARGET,alias,explicit_class
VERSION="eligibility-v2.2"
NON_EQUITY={"etf","warrant","rights","preferred","debt","etn","fund","trust"}
def has(pattern,name):return bool(re.search(pattern,name,re.I))
def normalized(name):
    n=str(name or "").lower()
    n=re.sub(r"(?:\s*\(\s*(?:de|the)\s*\)|\s*/(?:de|new)/\s*|\s+new\s*$)","",n)
    n=re.sub(r"^\s*d/b/a\s+","",n)
    n=re.sub(r"\b(?:corporation|corp)\b","corp",n)
    n=re.sub(r"\b(?:company|co)\b","co",n)
    n=re.sub(r"\b(?:limited|ltd)\b","ltd",n)
    return re.sub(r"[^a-z0-9]","",n)
def classify(r,e=None):
    e=e or {};name=" ".join((r.get("company_name") or "").split());t=r["ticker"];sic=str(e.get("sic") or "")
    cls,_=explicit_class(name,r.get("etf_flag"))
    adr=has(r"\b(?:american depositary|american depository|ads|adss|adr|adrs)\b",name)
    partnership=has(r"\b(?:common units?|limited partnership units?|limited partner interests|limited partnership interests|units of limited partnership)\b",name)
    partnership=partnership or (has(r"\b(?:L\.?\s*P\.?|limited partnership)\b",name) and has(r"\bunits?\s*$|\blimited partnership\s*$",name) and not has(r"\b(?:warrants?|rights?|preferred|preference|units? (?:consisting|each|representing))\b",name))
    adr=adr or has(r"\bglobal depositary shares?.*\bcommon stocks?\b",name)
    common=has(r"\b(?:common stocks?|common shares?|ordinary shares?|ordinary stocks?|ord shares?|common equity|capital stocks?|registered shares?|(?:new york|ny) registry shares?|(?:common )?subordinate voting shares?|limited voting shares?|class [a-z0-9]+ (?:subordinate voting |limited voting |voting |non-voting )?shares?|common stcok|common new|common\s*$|common\s*\(canada\)|class [a-z0-9]+ common\s*$)\b",name)
    if r["kind"]!="listing":return "UNRESOLVED",cls,"absent from current directory"
    if r["exchange"] not in TARGET:return "EXCLUDED",cls,"outside approved exchange scope"
    if r.get("identity_changed") or r.get("state")=="identity_review" or str(r.get("sec_match","")).startswith("ambiguous"):return "UNRESOLVED",cls,"ambiguous security identity"
    if cls in NON_EQUITY and not (cls=="rights" and adr):return "EXCLUDED",cls,"explicit non-equity security: "+cls
    if has(r"\b(?:mortgage bonds?|asset.backed trust securities|structured repackaged|synthetic fixed.income securities|STRATS|CorTS|corporate backed trust securities)\b",name):return "EXCLUDED","debt","explicit debt or structured security"
    forms=set(e.get("recent_forms",[]))
    if forms & {"N-CSR","N-CSRS","N-CEN","N-PORT","NPORT-P","N-2","N-2/A","N-54A","N-54C"} or has(r"\b(?:business development company|BDC)\b",name):
        return "EXCLUDED","fund","SEC investment-company filing or explicit BDC"
    if has(r"\b(?:preferred|preference|pfd|prd)\b",name):return "EXCLUDED","preferred","explicit preferred instrument"
    if has(r"\b(?:obligation notes|option note unit|corporate backed tr certs|corp backed tr certs)\b",name):return "EXCLUDED","debt","explicit note or certificate"
    # Generic depositary shares are not necessarily ADRs.
    if has(r"\bdepositary shares?\b",name) and not adr:return "UNRESOLVED",cls,"depositary class needs evidence"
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
    reit=bool(sec_match and sec_exact and (has(r"\b(?:REIT|real estate investment trust)\b",name) or sic=="6798" and has(r"\bshares of beneficial interest\b",name)))
    # Abbreviated class descriptions require exact issuer corroboration.
    abbreviated=bool(sec_match and sec_exact and re.fullmatch(r"\d{4}",sic) and sic not in {"0000","6770","6722","6726","6189"} and has(r"\bclass [a-z0-9]+\s*$",name) and normalized(re.sub(r"(?:\s*-\s*)?\bclass [a-z0-9]+\s*$","",name,flags=re.I))==normalized(r.get("sec_name")))
    common=common or abbreviated
    if adr or partnership or common or reit or cls in {"common_equity","adr_equity"}:
        return "ELIGIBLE","adr_equity" if adr else "partnership_equity" if partnership else "reit_equity" if reit or sic=="6798" else "common_equity","explicit listed equity; financial coverage assessed separately"
    # Bare issuer name alone is insufficient. Require SEC corroboration, valid
    # operating SIC and exact normalized issuer name, with no non-equity markers.
    operating=bool(re.fullmatch(r"\d{4}",sic) and sic not in {"0000","6770","6722","6726","6189"})
    if sec_match and sec_exact and operating and normalized(name) and normalized(name)==normalized(r.get("sec_name")):
        return "ELIGIBLE","reit_equity" if sic=="6798" else "common_equity","listing and SEC issuer identity corroborate equity; no explicit non-equity marker"
    return "UNRESOLVED",cls,"security type or issuer identity needs evidence"
