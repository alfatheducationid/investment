"""Conditional collection release, independent of unfinished SCREEN/ANALYZE.
Only the existing TEST 100-name pilot can authorize production ingestion.
No trade paths, no new tables. Hourly coordinator shares the existing writer lock.
"""
import json,time
from datetime import date,timedelta
from . import pipeline
from .supabase_state import SupabaseState
from .incremental import latest_rows,delta
from .news import news_id
from .sources import yahoo_chart
from .market import normalize_chart
from .history_policy import years_before
KINDS=("market","financial","news")
def pilot_gate(pilot):
    if not pilot or not pilot.get("complete"):return "PILOT_NOT_COMPLETE"
    cohort=pilot.get("cohort",[]);results=pilot.get("results",{})
    if len(cohort)!=100 or len(set(cohort))!=100 or set(results)!=set(cohort):return "PILOT_COVERAGE_MISMATCH"
    for sid in cohort:
        if any(results[sid].get(k,{}).get("status")!="OK" for k in KINDS):return "PILOT_SOURCE_FAILURES_REVIEW_REQUIRED"
    return "PASS"
def verify(s,pilot,day):
    ids=set(pilot["cohort"])
    manifests=s.rows("raw_storage_manifest",{"select":"state_key,stock_id,record_count"},order="state_key.asc")
    for k in ("market","financial"):
        covered={m["stock_id"] for m in manifests if m["state_key"]==k+"/"+m["stock_id"] and m["record_count"]>0}
        if not ids.issubset(covered):raise RuntimeError(k+" missing manifest")
    for table in ("market_data","financials"):
        found={x["stock_id"] for x in s.rows(table,{"select":"stock_id"},order="stock_id.asc")}
        if not ids.issubset(found):raise RuntimeError(table+" missing summary")
    stocks=pipeline.eligible(s)
    if not ids.issubset(stocks):raise RuntimeError("pilot cohort no longer eligible")
    sample=sorted(ids)[:3];ab=next((sid for sid in ids if stocks[sid]["ticker"]=="AB"),None)
    if ab and ab not in sample:sample[-1]=ab
    report=[]
    for sid in sample:
        r=stocks[sid]
        # Reopen independent state adapter for read-back and source-based replay.
        fresh=SupabaseState("release-verification")
        if fresh.get("jobs/live100")!=pilot:raise RuntimeError("pilot checkpoint readback mismatch")
        for kind,tag in (("market","yahoo_daily"),("financial","sec_facts")):
            key=kind+"/"+sid;rows=fresh.get(key,[])
            if not rows:raise RuntimeError("empty persisted history")
            m=fresh.manifest(key)
            if delta(tag,list(latest_rows(tag,rows).values()),rows):raise RuntimeError("identical history replay not zero")
            fresh.put(key,rows)
            if fresh.manifest(key)["payload_sha256"]!=m["payload_sha256"]:raise RuntimeError("identical manifest replay changed hash")
        market=pipeline.market(fresh,r,day)
        financial=pipeline.financial(fresh,r,day)
        news=pipeline.collect_news(fresh,r,day)
        # Verify actual persisted snapshots and source article IDs.
        for kind in ("market","financial"):
            if not SupabaseState("release-verification").get(kind+"/"+sid,[]):raise RuntimeError("reopened archive missing")
        articles=fresh.get("news/"+sid,[])
        if len({x["id"] for x in articles})!=len(articles) or any(news_id(x["url"])!=x["id"] for x in articles):raise RuntimeError("news identity mismatch")
        report.append(dict(stock_id=sid,market=market,financial=financial,news=news,identical_replay="PASS"))
    return report
def market_session(day):
    # Use actual published completed US session, not weekday-only guesses.
    raw,url=yahoo_chart("SPY",1)
    m=normalize_chart(raw,"SPY",url,years_before(day,1).isoformat())
    sessions=[x["price_date"] for x in m["rows"] if x["price_date"]<day.isoformat()]
    if not sessions or max(sessions)<(day-timedelta(days=7)).isoformat():raise RuntimeError("market calendar unavailable")
    return max(sessions)
def seed(s,pilot):
    # The pilot is real production-compatible ingestion, but not a full-universe gate.
    for name in ("collect-market","collect-financial","collect-news"):
        k="jobs/"+name
        if not s.get(k,{}):
            s.put(k,dict(mode="initial",pending=[],attempted_initial=sorted(pilot["cohort"]),initial_complete=False,results={},cycle=pilot["day"]))
def due(job,day,ids,session=None,last_session=None):
    if job.get("pending") or not job.get("initial_complete") or set(ids)-set(job.get("attempted_initial",[])):return True
    if session is not None:return session!=last_session
    return job.get("cycle")!=day.isoformat()
def run(s,day,budget=None):
    release=s.get("jobs/collection-release",{})
    classification=s.get("jobs/universe-classification",{})
    if classification.get("classification_version")!=pipeline.ELIGIBILITY_VERSION or classification.get("status")!="VERIFIED":
        result=pipeline.ensure_classification(s)
        print(json.dumps(dict(stage="universe_reclassification",result=result)),flush=True)
    pilot=s.get("jobs/live100",{})
    generation=s.get("jobs/universe-publish",{}).get("generation")
    if release.get("status")!="RELEASED" or release.get("classification_version")!=pipeline.ELIGIBILITY_VERSION:
        gate=pilot_gate(pilot)
        if gate!="PASS":
            print(json.dumps(dict(status="GATED",reason=gate,attempted=len(pilot.get("results",{})))),flush=True)
            return
        verification=s.get("jobs/collection-verification",{})
        try:
            if verification.get("status")=="PASS" and verification.get("classification_version")==pipeline.ELIGIBILITY_VERSION and verification.get("generation")==generation and verification.get("cohort")==pilot["cohort"] and len(verification.get("report",[]))==3:
                report=verification["report"]
                if not set(pilot["cohort"]).issubset(pipeline.eligible(s)):raise RuntimeError("pilot cohort no longer eligible")
            else:
                report=verify(s,pilot,day)
                s.put("jobs/collection-verification",dict(status="PASS",day=day.isoformat(),report=report,classification_version=pipeline.ELIGIBILITY_VERSION,generation=generation,cohort=pilot["cohort"]))
        except (RuntimeError,ValueError,KeyError,OSError) as e:
            s.put("jobs/collection-release",dict(status="BLOCKED",reason=str(e)[:200]))
            raise
        seed(s,pilot)
        release=dict(status="RELEASED",verified=report,release_day=day.isoformat(),universe_day=day.isoformat(),last_market_session=None,classification_version=pipeline.ELIGIBILITY_VERSION,generation=generation)
        s.put("jobs/collection-release",release)
    # Backfill batches may need longer than an hourly scheduling interval.
    # Cap the run below the existing 350-minute runner timeout.
    initial_backfill=any(not s.get('jobs/'+k,{}).get('initial_complete') for k in ('collect-market','collect-financial','collect-news'))
    if budget is None:budget=5*3600 if initial_backfill else 48*60
    deadline=time.monotonic()+budget
    if day-date.fromisoformat(release["universe_day"])>=timedelta(days=7):
        result=pipeline.universe(s)
        release["universe_day"]=day.isoformat()
        s.put("jobs/collection-release",release)
        print(json.dumps(dict(stage="universe",result=result)),flush=True)
    stocks=pipeline.eligible(s);newsstocks,unmapped=pipeline.news_universe(s)
    session=market_session(day)
    if release.get("news_expire_day")!=day.isoformat():
        s.expire_news(day);release["news_expire_day"]=day.isoformat()
        s.put("jobs/collection-release",release)
    stages=(("collect-market",pipeline.market,stocks),("collect-financial",pipeline.financial,stocks),("collect-news",pipeline.collect_news,newsstocks))
    initial_done=set()
    # One direct 1,000-name initial batch per collector, no 100-name sub-batches.
    # Allocate remaining wall-clock time fairly so a slow source cannot starve the others.
    # Every ticker retains its persistent checkpoint.
    while time.monotonic()<deadline:
        worked=False
        for stage_index,(name,fn,universe) in enumerate(stages):
            if time.monotonic()>=deadline:break
            j=s.get("jobs/"+name,{})
            if name in initial_done:continue
            if not due(j,day,universe,session if name=="collect-market" else None,release.get("last_market_session")):continue
            # A completed NY date cycle can still be due for a new session.
            if name=="collect-market" and j.get("initial_complete") and not j.get("pending") and j.get("cycle")==day.isoformat() and session!=release.get("last_market_session"):
                # The same-day market cycle already processed prior completed session.
                release["last_market_session"]=session;s.put("jobs/collection-release",release);continue
            slice_deadline=deadline
            if initial_backfill and not j.get('initial_complete'):
                remaining_stages=len(stages)-stage_index
                slice_deadline=min(deadline,time.monotonic()+max(0,deadline-time.monotonic())/remaining_stages)
            result=pipeline.batch(s,name,day,fn,universe,deadline=slice_deadline)
            worked=worked or bool(result['processed'])
            print(json.dumps(dict(stage=name,**result)),flush=True)
            if result["mode"]=="initial":initial_done.add(name)
            if name=="collect-market" and result["initial_complete"] and not result["pending"]:
                release["last_market_session"]=session;s.put("jobs/collection-release",release)
        if not worked:break
    print(json.dumps(dict(status="COLLECTION_RELEASED",eligible=len(stocks),news_eligible=len(newsstocks),unmapped_portfolio=unmapped)),flush=True)
def main():
    run(SupabaseState("universe"),pipeline.today())
if __name__=="__main__":main()
