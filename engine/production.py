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
    stocks,unmapped=pipeline.news_universe(s) if stage=="collect-news" else (pipeline.eligible(s),[])
    if stage=="collect-market":
        from .market_health import run as market_health_run
        return market_health_run(s,stocks,day)
    job=s.get("jobs/"+stage,{})
    if stage=="collect-financial" and hasattr(s,"financial_schema_version"):
        from .financial import FACT_SCHEMA_VERSION
        schema=s.get("jobs/financial-schema-refresh",{})
        if not job.get("pending") and job.get("initial_complete") and schema.get("version")!=FACT_SCHEMA_VERSION:
            job=dict(job,mode="maintenance",pending=sorted(stocks),results={},cycle=day.isoformat())
            s.put("jobs/"+stage,job)
            s.put("jobs/financial-schema-refresh",dict(version=FACT_SCHEMA_VERSION,status="QUEUED",target=len(stocks)))
    if stage=="collect-financial" and hasattr(s,"save_financial_health") and not job.get("pending") and job.get("cycle")==day.isoformat():
        from .financial_health import retryable
        retry=[sid for sid,x in job.get("results",{}).items() if sid in stocks and x.get("status")=="FAILED" and retryable(x.get("reason"))]
        if retry:
            job=dict(job,pending=sorted(retry),mode="maintenance")
            s.put("jobs/"+stage,job)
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
    print(json.dumps(run(SupabaseState(a.stage),a.stage,pipeline.today()),sort_keys=True),flush=True)
if __name__=="__main__":main()
