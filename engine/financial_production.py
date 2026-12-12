"""Two-phase financial collection: SEC filing check, then selective source refresh.
One existing collector/checkpoint; no additional database tables or workflows."""
import json,time
from functools import lru_cache
from datetime import datetime,timezone,date
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from . import pipeline
from .financial import FACT_SCHEMA_VERSION
from .financial_health import audit,retryable,reports,ANNUAL
from .analytics import profile,PROFILES
from .analytics import fundamentals
from .filing_evidence import references
VERSION="financial-two-phase-v1"

def needs_refresh(row,health,ids,facts,day):
    data=(row or {}).get("data",{})
    prior=set((row or {}).get("filing_ids") or [])
    key=pipeline.digest([FACT_SCHEMA_VERSION,sorted(ids),health.get("latest_filing"),health.get("latest_annual")])
    reasons=[]
    if not row or not facts:reasons.append("MISSING_ARCHIVE")
    if data.get("fact_schema_version")!=FACT_SCHEMA_VERSION:reasons.append("OUTDATED_FACT_SCHEMA")
    if set(ids)-prior:reasons.append("NEW_SEC_FILING")
    if health.get("filing_status") in ("STALE","FILING_UNVERIFIED"):reasons.append("LATEST_FILING_NOT_IN_ARCHIVE")
    annual=health.get("latest_annual")
    if annual and not any(x.get("accession")==annual["accession"] and x.get("end")==annual["period"] for x in facts):
        reasons.append("ANNUAL_FILING_NOT_IN_ARCHIVE")
    # A current-schema companyfacts pull cannot guarantee missing custom tags
    # or specialist metrics. Preserve the gap, don't repeatedly download the
    # same historical source solely because a derived factor is unavailable.
    if health.get("metric_status")=="INCOMPLETE":health["metric_gap_action"]="SOURCE_MAPPING_OR_ISSUER_EVIDENCE_REQUIRED" if not reasons else "REASSESS_AFTER_REFRESH"
    # If the exact source version was already refreshed successfully today,
    # retain unresolved evidence rather than repeatedly pulling the same data.
    old=data.get("health") or {}
    same=old.get("refresh_key")==key and old.get("refresh_date")==day.isoformat()
    if same and not any(x in reasons for x in ("MISSING_ARCHIVE","OUTDATED_FACT_SCHEMA","NEW_SEC_FILING")):reasons=[]
    return reasons,key

@lru_cache(maxsize=1)
def proof_code():
    from .change_detection import code_identity
    return code_identity("financial_production.py","financial_health.py","analytics.py","normalization.py","financial.py","incremental.py")
def reusable_health(row,manifest,stock,sub,ids,day):
    data=(row or {}).get("data") or {}
    old=data.get("health") or {}
    proof=old.get("archive_proof") or {}
    if not manifest or not manifest.get("payload_sha256") or proof.get("hash")!=manifest["payload_sha256"]:return None
    if data.get("fact_schema_version")!=FACT_SCHEMA_VERSION or proof.get("version")!=1 or proof.get("code")!=proof_code():return None
    if set(ids)-set((row or {}).get("filing_ids") or []):return None
    if old.get("filing_status")!="LATEST" or not proof.get("annual_matched") or old.get("refresh_needed"):return None
    if not proof.get("audited_day") or day.isoformat()<proof["audited_day"] or proof.get("max_filed","9999")>proof["audited_day"]:return None
    if proof.get("stock_context")!=pipeline.digest([profile(stock),stock.get("issuer_evidence",{})]):return None
    rr=reports(sub,day);latest=rr[-1] if rr else None
    annual=next((x for x in reversed(rr) if x["form"] in ANNUAL),None)
    if latest!=old.get("latest_filing") or annual!=old.get("latest_annual"):return None
    if old.get("required_metrics")!=list(PROFILES.get(profile(stock),{})) or not isinstance(data.get("annual_metrics"),dict):return None
    return dict(old,checked_at=datetime.now(timezone.utc).isoformat())
def check_one(s,stock,day):
    sid=stock["id"]
    cik=stock.get("cik")
    if not cik:raise ValueError("CIK missing")
    row=s.one("financials",{"stock_id":"eq."+sid})
    sub=pipeline.submissions(cik)
    ids=pipeline.filing_ids(sub)
    manifest=s.manifest("financial/"+sid) if hasattr(s,"manifest") else None
    from .financial_evidence import build as build_valuation_proof,usable as usable_valuation_proof
    cached=reusable_health(row,manifest,stock,sub,ids,day)
    if cached is not None and usable_valuation_proof(cached.get("valuation_context_proof"),manifest,stock,profile(stock),day):
        if sub.get("cik") is not None:cached["research_sources"]=references(sub,day)
        if hasattr(s,"save_financial_health_from_row"):s.save_financial_health_from_row(sid,row,cached)
        else:s.save_financial_health(sid,cached)
        return dict(status="CHECKED",filing_status=cached["filing_status"],annual_status=cached["annual_status"],metric_status=cached["metric_status"],refresh_reasons=[],refresh_key=pipeline.digest([FACT_SCHEMA_VERSION,sorted(ids),cached.get("latest_filing"),cached.get("latest_annual")]))
    facts=s.download(manifest) if manifest and hasattr(s,"download") else s.get("financial/"+sid,[]) or []
    health=audit(stock,sub,facts,day)
    annual=health.get("latest_annual")
    if manifest and facts and s.manifest("financial/"+sid)==manifest:
        health["archive_proof"]=dict(version=1,code=proof_code(),hash=manifest["payload_sha256"],audited_day=day.isoformat(),
            max_filed=max((x.get("filed") or "" for x in facts),default=""),
            annual_matched=bool(annual and any(x.get("accession")==annual["accession"] and x.get("end")==annual["period"] for x in facts)),
            stock_context=pipeline.digest([profile(stock),stock.get("issuer_evidence",{})]))
        try:health["valuation_context_proof"]=build_valuation_proof(stock,facts,day,manifest["payload_sha256"])
        except (ValueError,KeyError,TypeError,RuntimeError,ZeroDivisionError):pass # full analysis fallback
    # Source links are taken from the submissions response already fetched.
    # No additional per-name requests or assertion of reviewed guidance.
    if sub.get("cik") is not None:health["research_sources"]=references(sub,day)
    reasons,key=needs_refresh(row,health,ids,facts,day)
    health["refresh_needed"]=bool(reasons)
    health["refresh_reasons"]=reasons
    previous=((row or {}).get("data") or {}).get("health") or {}
    for k in ("refresh_key","refresh_date"):
        if k in previous:health[k]=previous[k]
    if row and facts:
        # Only update health and recomputed annual metrics. Never call
        # archive(), rewrite the rolling history, or fetch companyfacts here.
        if hasattr(s,"save_financial_health_from_row"):s.save_financial_health_from_row(sid,row,health,metrics=fundamentals(facts))
        else:s.save_financial_health(sid,health,metrics=fundamentals(facts))
    return dict(status="CHECKED",filing_status=health["filing_status"] if row and facts else "MISSING",annual_status=health["annual_status"],metric_status=health["metric_status"],refresh_reasons=reasons,refresh_key=key)

def refresh_one(s,stock,day,key):
    r=pipeline.financial(s,stock,day,force_refresh=True,refresh_key=key)
    return dict(status="REFRESHED",**r)

def run(s,stocks,day,*,limit=1000,budget=5*3600,workers=3):
    gen=s.get("jobs/universe-publish",{}).get("generation")
    job=s.get("jobs/collect-financial",{}) or {}
    # Migration requeues every eligible security for a cheap filing check;
    # it does not delete or redownload the existing financial histories.
    if job.get("engine_version")!=VERSION or job.get("generation")!=gen or (job.get("cycle")!=day.isoformat() and not job.get("pending")):
        job=dict(engine_version=VERSION,generation=gen,cycle=day.isoformat(),mode="maintenance",initial_complete=bool(job.get("initial_complete")),attempted_initial=sorted(set(job.get("attempted_initial",[]))&set(stocks)),check_pending=sorted(stocks),refresh_pending={},results={},check_results={},refresh_results={})
    else:
        job["check_pending"]=[x for x in job.get("check_pending",[]) if x in stocks]
        job["refresh_pending"]={k:v for k,v in job.get("refresh_pending",{}).items() if k in stocks}
        known=set(job.get("check_results",{}))|set(job["check_pending"])
        job["check_pending"].extend(sorted(set(stocks)-known))
    if job.get("fact_schema_version")==FACT_SCHEMA_VERSION and job.get("cycle")==day.isoformat() and job.get("phase")=="COMPLETE" and not job["check_pending"] and not job["refresh_pending"] and set(job.get("check_results",{}))==set(stocks):
        from .change_detection import skip_result
        unresolved=sum(x.get("status")=="FAILED" for x in job.get("results",{}).values())
        return skip_result("collect-financial",job,"DAILY_CHECK_COMPLETE",
            phase="COMPLETE",checked=0,refreshed=0,check_pending=0,refresh_pending=0,retryable=0,unresolved_attempts=unresolved,initial_complete=job.get("initial_complete"))
    if job.get("fact_schema_version")!=FACT_SCHEMA_VERSION:
        # Recheck completed names once for genuinely new material driver schema.
        # Preserve the existing queue and initial-attempt coverage; no deletion.
        job["check_pending"]=sorted(stocks)
        job["check_results"]={}
        job["refresh_results"]={}
        job["fact_schema_version"]=FACT_SCHEMA_VERSION
    deadline=time.monotonic()+budget
    attempted=set(job["attempted_initial"]);processed=0;checked=0;refreshed=0
    def save():
        job["pending"]=sorted(set(job["check_pending"])|set(job["refresh_pending"]))
        job["phase"]="FILING_CHECK" if job["check_pending"] else "SELECTIVE_REFRESH" if job["refresh_pending"] else "COMPLETE"
        job["attempted_initial"]=sorted(attempted)
        job["initial_complete"]=set(stocks).issubset(attempted)
        job["checked_count"]=len(set(job.get("check_results",{}))&set(stocks))
        s.put("jobs/collect-financial",job)
    def invoke(sid,phase):
        try:
            if phase=="check":return check_one(s,stocks[sid],day)
            return refresh_one(s,stocks[sid],day,job["refresh_pending"][sid]["key"])
        except (ValueError,RuntimeError,KeyError,TypeError,OSError,EOFError) as e:
            return dict(status="FAILED",reason=str(e)[:200],retryable=retryable(str(e)))
    save()
    # Each pending name is tried at most once per invocation. Retryable
    # failures remain queued for the existing 30-minute recovery mechanism.
    # Three workers are bounded; SEC request pacing is retained in sources.
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for phase in ("check","refresh"):
            if time.monotonic()>=deadline:break
            todo=list(job["check_pending"]) if phase=="check" else sorted(job["refresh_pending"])
            for start in range(0,len(todo),limit):
                if time.monotonic()>=deadline:break
                chunk=todo[start:start+limit]
                for pos in range(0,len(chunk),workers):
                    if time.monotonic()>=deadline:break
                    group=chunk[pos:pos+workers]
                    batch=list(pool.map(lambda sid:invoke(sid,phase),group))
                    for sid,r in zip(group,batch):
                        attempted.add(sid);processed+=1
                        job["results"][sid]=r
                        if phase=="check":
                            checked+=1;job["check_results"][sid]=r
                            if r["status"]=="CHECKED":
                                job["check_pending"].remove(sid)
                                if r["refresh_reasons"]:
                                    job["refresh_pending"][sid]=dict(key=r["refresh_key"],reasons=r["refresh_reasons"])
                            elif not r.get("retryable"):job["check_pending"].remove(sid)
                        else:
                            refreshed+=int(r["status"]=="REFRESHED")
                            job["refresh_results"][sid]=r
                            if r["status"]=="REFRESHED" or not r.get("retryable"):job["refresh_pending"].pop(sid,None)
                    if processed%100<workers:save()
                save()
                print(json.dumps(dict(stage="financial_"+phase,checked=checked,refreshed=refreshed,pending=len(job["pending"]),check_pending=len(job["check_pending"]),refresh_pending=len(job["refresh_pending"]))),flush=True)
    if s.get("jobs/universe-publish",{}).get("generation")!=gen:raise RuntimeError("universe changed during financial collection")
    save()
    return dict(status="COLLECTION",stage="collect-financial",phase=job["phase"],processed=processed,checked=checked,refreshed=refreshed,pending=len(job["pending"]),check_pending=len(job["check_pending"]),refresh_pending=len(job["refresh_pending"]),retryable=sum(x.get("status")=="FAILED" and x.get("retryable",False) for x in job["results"].values()),initial_complete=job["initial_complete"],results=dict(Counter(x["status"] for x in job["results"].values())))
