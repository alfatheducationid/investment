"""Versioned universe decisions from complete listing and stored SEC evidence.
No update/delete of master stocks, no transactions, no forced resolution."""
import hashlib,json,re
from collections import Counter
from urllib.parse import urlencode
from .universe import SnapshotStore,TARGET,alias
from .object_storage import Storage
from .ingestion import canonical

VERSION="eligibility-v1.1"
def has(pattern,name):return bool(re.search(pattern,name,re.I))
def decide(r,review):
    state=r["state"]; name=r.get("company_name") or ""; cls=r.get("classification","unclassified")
    ev=review.get("evidence",{}) if review else {}
    evid=next((e for e in ev.get("sec_evidence",[]) if str(e.get("cik"))==str(r.get("sec_cik") or r.get("prior_cik"))),{})
    sic=evid.get("sic","")
    matched=bool(r.get("existing_id"))
    same_cik=bool(r.get("sec_cik") and r.get("sec_cik")==r.get("prior_cik"))
    sec_exact=any(alias(t)==alias(r["ticker"]) for t in evid.get("tickers",[]))
    operating=bool(sec_exact and re.fullmatch(r"\d{4}",sic) and sic not in {"0000","6770","6722","6726"} and evid.get("annual_filings") and evid.get("entity_type")!="investment")
    def result(status,c,reason):return status,c,reason
    if r["kind"]=="existing_only":
        return result("UNRESOLVED",cls,"absent from current listing; security-level effective delisting or symbol change not confirmed")
    if r["exchange"] not in TARGET:return result("EXCLUDED",cls,"outside approved exchange scope")
    if state=="identity_review" or r.get("identity_changed") or r.get("exchange_changed") or r.get("existing_match","").startswith("ambiguous"):
        return result("UNRESOLVED",cls,"identity or exchange conflict; preserve prior security")
    if r.get("etf_flag")=="Y" or cls=="etf":return result("EXCLUDED","etf","official ETF flag")
    if has(r"\b(?:warrants?|wts)\b",name):return result("EXCLUDED","warrant","explicit warrant instrument")
    if has(r"\b(?:preferred|preference|pfd|prd)\b",name):
        return result("EXCLUDED","preferred","explicit preferred security or preferred underlying")
    if has(r"\b(?:senior notes?|subordinated notes?|debentures?|bonds? due|notes? due|obligation notes|debt securities)\b",name):
        return result("EXCLUDED","debt","explicit debt security")
    if has(r"\b(?:exchange.traded notes?|etn)\b",name):return result("EXCLUDED","etn","explicit exchange traded note")
    if has(r"\b(?:fund(?:,?\s+inc\.?|\s+common|\s+shares|\s+of beneficial interest)|closed.end fund|income trust|municipal fund|bond fund|investment fund|income fund)\b",name) or sic in {"6722","6726"} or evid.get("entity_type")=="investment" or cls=="bdc_equity":
        return result("EXCLUDED","fund_or_investment_company","fund or investment company evidence; outside ordinary operating-company scope")
    # ADR language may contain 'right to receive' or 'unit'; do not interpret
    # those underlying-share descriptions as separate rights or bundled units.
    adr=has(r"\b(?:american depositary|american depository|ads each|adr)\b",name)
    partnership=has(r"\b(?:common units?|limited partnership units?|limited partner interests|limited partnership interests)\b",name) or (has(r"\b(?:L\.?P\.?)\b",name) and has(r"\bunits?\b",name))
    common=has(r"\b(?:common stock|common shares|ordinary shares|ordinary stock|common equity)\b",name)
    if not adr and not partnership and cls in {"rights","unit","warrant","preferred","debt","etn","fund","trust"}:
        return result("EXCLUDED",cls,"non-ordinary instrument from directory classification")
    if sic=="6770":return result("EXCLUDED","shell","SEC SIC 6770 blank checks")
    if cls in {"spac_equity","spac_candidate"}:
        return result("UNRESOLVED",cls,"SPAC or successor operating status needs current corporate-action evidence")
    if "$" in r["ticker"] and cls=="unclassified":return result("UNRESOLVED",cls,"preferred-style symbol but class not explicit")
    corrected="adr_equity" if adr else "partnership_equity" if partnership else cls
    if state=="eligible_existing" and corrected in {"common_equity","adr_equity","reit_equity","partnership_equity"}:
        return result("ELIGIBLE",corrected,"current listing matched existing verified classification; provisional identity preserved")
    if (adr or partnership or common or corrected in {"common_equity","adr_equity","reit_equity","partnership_equity"}) and operating and (same_cik or not matched):
        return result("ELIGIBLE",corrected if corrected!="unclassified" else "common_equity","explicit equity class and current SEC ticker, non-shell SIC and annual filing")
    if state=="excluded_existing" and not (adr or partnership):
        return result("EXCLUDED",cls,"prior non-equity classification matches current identity")
    return result("UNRESOLVED",corrected,"insufficient security-level or operating-company evidence")

def get(api,table,params):
    return api.rest(table+"?"+urlencode(params))
def post(api,table,conflict,rows,select):
    return api.rest(table+"?"+urlencode(dict(on_conflict=conflict,select=select)),"POST",rows)
def key(r):return r["kind"]+":"+str(r.get("exchange"))+":"+r["ticker"]
def main():
    st=SnapshotStore();api=Storage()
    m=st.request("universe_refresh_snapshots",dict(select="snapshot_sha256,summary",chunk_no="eq.0",order="observed_at.desc",limit=1))
    if len(m)!=1:raise RuntimeError("complete snapshot required")
    sid=m[0]["snapshot_sha256"];summary=m[0]["summary"]
    chunks=st.request("universe_refresh_snapshots",dict(select="records,chunk_no",snapshot_sha256="eq."+sid,chunk_no="gt.0",order="chunk_no.asc",limit=1000))
    rows=[r for c in chunks for r in c["records"]]
    expected=summary["all_listings"]+summary["state_counts"].get("possible_delisting_or_symbol_change",0)+summary["state_counts"].get("existing_outside_scope",0)
    if len(rows)!=expected or len({key(r) for r in rows})!=expected:raise RuntimeError("snapshot coverage mismatch")
    reviews=get(api,"universe_review_evidence",dict(select="record_key,evidence_sha256,evidence,observed_at",snapshot_sha256="eq."+sid,order="observed_at.desc,evidence_sha256.asc",limit=1000))
    latest={}
    for e in reviews:
        if hashlib.sha256(canonical(e["evidence"])).hexdigest()!=e["evidence_sha256"]:raise RuntimeError("evidence integrity mismatch")
        latest.setdefault(e["record_key"],e)
    from .universe_review import REVIEW,SPECIAL
    flagged=[r for r in rows if r["state"] in REVIEW or (r["state"]=="eligible_existing" and r["classification"] in SPECIAL)]
    if any(key(r) not in latest for r in flagged):raise RuntimeError("missing flagged review")
    output=[]
    for r in rows:
        k=key(r);e=latest.get(k)
        status,cls,reason=decide(r,e)
        output.append(dict(record_key=k,ticker=r["ticker"],exchange=r.get("exchange"),existing_stock_id=r.get("existing_id"),status=status,classification=cls,reason=reason,evidence_sha256=e["evidence_sha256"] if e else None,registration_required=status=="ELIGIBLE" and r.get("existing_id") is None))
    output.sort(key=lambda r:r["record_key"])
    # If multiple current securities point at one old stock ID, do not reuse
    # that ID for any of the eligible rows until security identity is resolved.
    ids=Counter(r["existing_stock_id"] for r in output if r["status"]=="ELIGIBLE" and r["existing_stock_id"] is not None)
    for r in output:
        if r["status"]=="ELIGIBLE" and ids[r["existing_stock_id"]]>1:
            r.update(status="UNRESOLVED",reason="multiple live securities mapped to one old stock ID")
    stats=dict(total=len(output),all_states=dict(Counter(r["status"] for r in output)),target_listing_states=dict(Counter(r["status"] for r in output if r["record_key"].startswith("listing:") and r["exchange"] in TARGET)),eligible_registered=sum(r["status"]=="ELIGIBLE" and not r["registration_required"] for r in output),eligible_registration_required=sum(r["registration_required"] for r in output),reviews_reused=len(flagged),new_sec_requests=0,master_stocks_modified=False)
    run=hashlib.sha256(canonical([sid,VERSION,output])).hexdigest()
    inserted=0
    for i in range(0,len(output),500):
        batch=[dict(r,run_sha256=run) for r in output[i:i+500]]
        inserted+=len(post(api,"universe_eligibility","run_sha256,record_key",batch,"record_key"))
    verified=[]
    for i in range(0,len(output),500):
        page=get(api,"universe_eligibility",dict(select="record_key,ticker,exchange,existing_stock_id,status,classification,reason,evidence_sha256,registration_required",run_sha256="eq."+run,order="record_key.asc",offset=i,limit=500))
        verified.extend(page)
    if canonical(sorted(verified,key=lambda r:r["record_key"]))!=canonical(output):raise RuntimeError("eligibility read-back differs")
    manifest=dict(run_sha256=run,snapshot_sha256=sid,rule_version=VERSION,record_count=len(output),summary=stats)
    post(api,"universe_eligibility_runs","run_sha256",[manifest],"run_sha256")
    replay=post(api,"universe_eligibility","run_sha256,record_key",[dict(output[0],run_sha256=run)],"record_key")
    if replay:raise RuntimeError("duplicate inserted")
    print(json.dumps(dict(run=run,inserted=inserted,verified_records=len(verified),replay_inserted=len(replay),**stats),sort_keys=True))
if __name__=="__main__":main()
