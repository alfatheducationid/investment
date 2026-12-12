"""Independent production entry points; never write trades or research."""
import argparse,json
from . import pipeline
from .collection_release import market_session,due
from .supabase_state import SupabaseState
COLLECTORS={"collect-market":pipeline.market,"collect-financial":pipeline.financial,"collect-news":pipeline.collect_news}
def run(s,stage,day):
    published=s.get("jobs/universe-publish",{})
    cls=s.get("jobs/universe-classification",{})
    release=s.get("jobs/collection-release",{})
    if release.get("status")!="RELEASED" or release.get("classification_version")!=pipeline.ELIGIBILITY_VERSION:
        return dict(status="GATED",reason="collection release not verified")
    if published.get("status")!="complete" or cls.get("status")!="VERIFIED" or cls.get("classification_version")!=pipeline.ELIGIBILITY_VERSION:
        return dict(status="GATED",reason="universe publication or classification not verified")
    if stage=="universe":
        return pipeline.universe(s)
    # Verify no-work gates with compact checkpoints before fetching 5k/13k
    # stock metadata. Legacy or incomplete checkpoints take the normal path.
    n=(cls.get("statuses") or {}).get("ELIGIBLE")
    gen=published.get("generation")
    if n and gen and cls.get("total")==published.get("count") and hasattr(s,"job_projection"):
        if stage=="collect-market":
            from .market_health import calendar,clean_session,completed_attempts
            cal=calendar();old=s.get("jobs/market-health",{})
            j=s.job_projection("collect-market",["cycle","last_market_session","market_health_session","last_attempted_market_session","pending","initial_complete"])
            if clean_session(old,j,cal,gen,n):
                return dict(status="UP_TO_DATE",stage=stage,reason="SESSION_CURRENT_NO_KNOWN_GAPS",processed=0,pending=0)
            retry=s.job_projection("market-health-repair",["session","generation","attempted"])
            if completed_attempts(old,j,retry,cal,gen,n):
                unresolved=old["repair"].get("unresolved",0)
                return dict(status="SESSION_ATTEMPTS_COMPLETE" if unresolved else "UP_TO_DATE",stage=stage,unresolved=unresolved,processed=0,pending=0)
        if stage=="collect-financial":
            from .financial_production import VERSION
            from .financial import FACT_SCHEMA_VERSION
            j=s.job_projection("collect-financial",["engine_version","fact_schema_version","generation","cycle","phase","pending","checked_count","initial_complete"])
            if j.get("engine_version")==VERSION and j.get("fact_schema_version")==FACT_SCHEMA_VERSION and j.get("generation")==gen and j.get("cycle")==day.isoformat() and j.get("phase")=="COMPLETE" and j.get("pending")==[] and j.get("checked_count")==n:
                return dict(status="UP_TO_DATE",stage=stage,reason="DAILY_CHECK_COMPLETE",processed=0,pending=0,retryable=0)
    stocks,unmapped=pipeline.news_universe(s) if stage=="collect-news" else (pipeline.eligible(s),[])
    if stage=="collect-market":
        from .market_health import run as market_health_run
        return market_health_run(s,stocks,day)
    if stage=="collect-financial" and hasattr(s,"save_financial_health"):
        from .financial_production import run as financial_run
        return financial_run(s,stocks,day)
    job=s.get("jobs/"+stage,{})
    session=market_session(day) if stage=="collect-market" else None
    last_session=job.get("last_market_session")
    # Legacy coordinator used the release checkpoint for last completed session.
    if stage=="collect-market" and not last_session:last_session=release.get("last_market_session")
    if not due(job,day,stocks,session,last_session):
        return dict(status="UP_TO_DATE",stage=stage,attempted=len(job.get("attempted_initial",[])))
    if stage=="collect-news":s.expire_news(day)
    # Initial target is exactly one direct 1,000-name batch, for every collector.
    # Maintenance resumes pending batches within the same bounded run.
    import time
    deadline=time.monotonic()+5*3600
    result=pipeline.batch(s,stage,day,COLLECTORS[stage],stocks,deadline=deadline)
    while result["mode"]=="maintenance" and result["pending"] and result["processed"] and time.monotonic()<deadline:
        result=pipeline.batch(s,stage,day,COLLECTORS[stage],stocks,deadline=deadline)
    if stage=="collect-market" and result["initial_complete"] and not result["pending"]:
        j=s.get("jobs/"+stage,{})
        j["last_market_session"]=session
        s.put("jobs/"+stage,j)
    if stage=="collect-financial":
        from .financial_health import retryable
        final=s.get("jobs/"+stage,{})
        result["retryable"]=sum(x.get("status")=="FAILED" and retryable(x.get("reason")) for x in final.get("results",{}).values())
    return dict(status="COLLECTION",stage=stage,**result,unmapped_portfolio_ids=unmapped)
def main():
    p=argparse.ArgumentParser();p.add_argument("stage",choices=["universe",*COLLECTORS]);a=p.parse_args()
    from .egress_budget import run_budgeted
    s=SupabaseState(a.stage)
    print(json.dumps(run_budgeted(s,lambda:run(s,a.stage,pipeline.today())),sort_keys=True),flush=True)
if __name__=="__main__":main()
