"""Completed US trading-session audit and bounded repair; no new tables.
Full-window coverage is not asserted when the listing start is unknown.
"""
import json,time
from datetime import datetime,date,timedelta,timezone
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import isfinite
from .history_policy import years_before
from .incremental import latest_rows
VERSION="market-health-v1"
CHUNK=400
def calendar(now=None):
    import exchange_calendars as xc
    now=now or datetime.now(timezone.utc)
    day=now.date()
    start=years_before(day,5)
    # NYSE, Nasdaq and NYSE American share the regular US equity session dates.
    # Listing-specific suspensions or extraordinary deviations require evidence.
    cal=xc.get_calendar("XNYS",start=str(start-timedelta(days=7)),end=str(day+timedelta(days=21)))
    rows=[(x.strftime("%Y-%m-%d"),cal.session_close(x).isoformat()) for x in cal.sessions_in_range(str(start),str(day+timedelta(days=14)))]
    sessions=[d for d,c in rows if datetime.fromisoformat(c)<=now]
    if not sessions:raise RuntimeError("calendar has no completed sessions")
    return dict(version=VERSION,calendar_source="exchange_calendars XNYS "+xc.__version__,as_of=now.isoformat(),window_start=str(start),sessions=sessions,expected_session=sessions[-1],recent_sessions=sessions[-6:],future_sessions=[dict(date=d,close=c) for d,c in rows if d>sessions[-1]])
def positive(x):return isinstance(x,(int,float)) and not isinstance(x,bool) and isfinite(x) and x>0
def valid(x):
    return all(positive(x.get(k)) for k in ("open","high","low","close","adjusted_close")) and x["high"]>=max(x["open"],x["close"],x["low"]) and x["low"]<=min(x["open"],x["close"],x["high"]) and isinstance(x.get("volume"),(int,float)) and isfinite(x["volume"]) and x["volume"]>=0
def inspect(stock,rows,sessions,sha=None):
    session=sessions[-1]; start=sessions[0]
    bars=latest_rows("yahoo_daily",rows)
    raw={k[0]:v for k,v in bars.items() if start<=k[0]<=session}
    observed=sorted(set(raw)&set(sessions))
    good={d for d in observed if valid(raw[d])}
    return describe(stock,observed,good,sessions,sha,raw[observed[-1]].get("close") if observed else None,
        len(set(raw)-set(sessions)),max((k[0] for k in bars),default=None))
def describe(stock,observed,good,sessions,sha,close,unexpected,raw_max):
    session=sessions[-1];start=sessions[0]
    observed=sorted(observed);observed_set=set(observed)
    first=observed[0] if observed else None
    last=observed[-1] if observed else None
    # Only explicit, verified security-level trading-start evidence is accepted.
    listing=stock.get("verified_listing_start") if stock.get("listing_start_verified") is True else None
    if listing:
        try:date.fromisoformat(listing)
        except (ValueError,TypeError):listing=None
    anchor=max(start,listing) if listing else first
    leading_known=bool(listing or first==start)
    expected=[d for d in sessions if anchor and anchor<=d<=session]
    absent=[d for d in expected if d not in observed_set]
    invalid=[d for d in expected if d in observed_set and d not in good]
    internal=[d for d in absent if last and d<=last]
    trailing=[d for d in absent if last and d>last]
    recent=[d for d in sessions[-201:] if (not anchor or d>=anchor) and d not in good]
    freshness="MISSING" if not observed else "FRESH" if session in good else "INVALID" if session in observed_set else "STALE"
    history="NO_DATA" if not observed else "GAPS" if internal or invalid else "LEADING_UNVERIFIED" if not leading_known else "COMPLETE" if not trailing else "TRAILING_MISSING"
    return dict(id=stock["id"],ticker=stock["ticker"],exchange=stock.get("exchange"),hash=sha,first=first,last=last,
      close=close if last and positive(close) else None,
      freshness=freshness,history=history,leading_verified=leading_known,expected=len(expected),available=len(good&set(expected)),
      missing=len(absent),internal=len(internal),trailing=len(trailing),invalid=len(invalid),
      gap_dates=internal,invalid_dates=invalid,recent_missing=len(recent),unexpected_dates=unexpected,raw_max_date=raw_max)
def roll_audit(stock,old,previous_sessions,sessions,sha):
    # Exact reclassification of an unchanged immutable archive. Never infer
    # previously unobserved data, future bars, or unexpected exchange dates.
    if not previous_sessions or not sessions or not old.get("first") or not old.get("last"):
        return None
    if old.get("hash")!=sha or old.get("freshness")=="READ_ERROR" or old.get("unexpected_dates")!=0:
        return None
    if not old.get("raw_max_date") or old["raw_max_date"]>previous_sessions[-1]:
        return None
    if sessions[0]<previous_sessions[0] or sessions[-1]<previous_sessions[-1]:
        return None
    # Require unchanged exchange calendar across the shared interval.
    if [d for d in previous_sessions if d>=sessions[0]]!=[d for d in sessions if d<=previous_sessions[-1]]:
        return None
    listing=stock.get("verified_listing_start") if stock.get("listing_start_verified") is True else None
    if listing and old["first"]<listing:return None
    missing=set(old["gap_dates"]);invalid=set(old["invalid_dates"])
    observed=[d for d in sessions if old["first"]<=d<=old["last"] and d not in missing]
    if not observed or observed[-1]!=old["last"]:return None
    return describe(stock,observed,set(observed)-invalid,sessions,sha,old.get("close"),0,old["raw_max_date"])
def read_one(s,stock,manifests,cal,old,previous_sessions=None):
    m=manifests.get("market/"+stock["id"]);sha=m["payload_sha256"] if m else None
    if old and old.get("hash")==sha and old.get("freshness")!="READ_ERROR":
        if previous_sessions==cal["sessions"]:return old
        rolled=roll_audit(stock,old,previous_sessions,cal["sessions"],sha)
        if rolled is not None:return rolled
    try:
        if m and hasattr(s,"market_audit"):
            compact=s.market_audit(m,stock,cal["sessions"])
            if compact is not None:return compact
        return inspect(stock,s.download(m) if m else [],cal["sessions"],sha)
    except (ValueError,KeyError,TypeError,RuntimeError,OSError,EOFError):
        return dict(id=stock["id"],ticker=stock["ticker"],exchange=stock.get("exchange"),hash=sha,freshness="READ_ERROR",history="UNVERIFIED",first=None,last=None,close=None,expected=None,available=None,missing=None,internal=None,trailing=None,invalid=None,gap_dates=[],invalid_dates=[],recent_missing=None,leading_verified=False)
def load_details(s,summary):
    cached=getattr(s,"_market_audit_details",None)
    if cached and cached[0]==summary.get("audit_id"):return cached[1]
    result={}
    for i in range(summary.get("chunks",0)):
        x=s.get("jobs/market-health-"+str(summary["slot"])+"-"+str(i),{})
        if x.get("audit_id")!=summary.get("audit_id"):return {}
        result.update({r["id"]:r for r in x["rows"]})
    s._market_audit_details=(summary.get("audit_id"),result)
    return result
def publish(s,stocks,cal,rows,prior,repair):
    from .pipeline import digest
    slot=1-int(prior.get("slot",1));ordered=sorted(rows,key=lambda r:r["id"])
    audit_id=digest([cal["as_of"],[(r["id"],r.get("hash"),r["freshness"],r["history"]) for r in ordered],repair])
    for i in range(0,len(ordered),CHUNK):
        s.put("jobs/market-health-"+str(slot)+"-"+str(i//CHUNK),dict(audit_id=audit_id,rows=ordered[i:i+CHUNK]))
    f=Counter(r["freshness"] for r in rows); hist=Counter(r["history"] for r in rows)
    summary=dict(version=VERSION,slot=slot,audit_id=audit_id,chunks=(len(rows)+CHUNK-1)//CHUNK,
      observed=datetime.now(timezone.utc).isoformat(),calendar={k:v for k,v in cal.items() if k!="sessions"},audit_sessions=cal["sessions"],
      generation=s.get("jobs/universe-publish",{}).get("generation"),eligible=len(stocks),audited=len(rows),freshness=dict(f),monitoring=dict(Counter(monitoring_status(r) for r in rows)),history=dict(hist),
      latest_stored=max((r["last"] for r in rows if r.get("last")),default=None),
      expected_bars=sum(r.get("expected") or 0 for r in rows),available_bars=sum(r.get("available") or 0 for r in rows),
      internal_missing_bars=sum(r.get("internal") or 0 for r in rows),trailing_missing_bars=sum(r.get("trailing") or 0 for r in rows),
      invalid_bars=sum(r.get("invalid") or 0 for r in rows),stocks_with_gaps=sum(bool((r.get("internal") or 0)+(r.get("invalid") or 0)) for r in rows),
      repair=repair)
    s.put("jobs/market-health",summary)
    s._market_audit_details=(audit_id,{r["id"]:r for r in ordered})
    return summary
def audit(s,stocks,cal,old=None):
    prior=s.get("jobs/market-health",{})
    previous_sessions=cal["sessions"] if old is not None else None
    if old is None:
        prev=prior.get("calendar",{})
        compatible=(prior.get("generation")==s.get("jobs/universe-publish",{}).get("generation") and prev.get("version")==VERSION and prev.get("calendar_source")==cal.get("calendar_source"))
        old=load_details(s,prior) if compatible else {}
        previous_sessions=prior.get("audit_sessions") if compatible else None
    manifests={m["state_key"]:m for m in s.rows("raw_storage_manifest",{"select":"state_key,stock_id,object_path,payload_sha256,compressed_bytes,record_count","state_key":"like.market/*"},order="state_key.asc") if m["state_key"].startswith("market/") and m["stock_id"] in stocks}
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(lambda st:read_one(s,st,manifests,cal,old.get(st["id"]),previous_sessions),stocks.values()))
    return rows
def monitoring_status(r):
    """Dashboard tolerance only; exact freshness still controls collection."""
    status=r["freshness"]
    if status=="FRESH":return "LATEST"
    if status!="STALE":return status
    lag=r.get("trailing")
    if lag is None:return "UNKNOWN"
    if lag<=2:return "ACCEPTABLE"
    if lag<=5:return "STALE"
    return "CRITICAL"
def repair_order(r):
    status=monitoring_status(r)
    return {"MISSING":0,"INVALID":1,"READ_ERROR":1,"CRITICAL":2,"STALE":3,"ACCEPTABLE":4}.get(status,5 if r["history"]=="GAPS" else 6)
def priority(r):
    if r["freshness"]=="MISSING":return 0
    if r["freshness"] in ("STALE","INVALID","READ_ERROR"):return 1
    if r["history"]=="GAPS":return 2
    return 3
def clean_session(old,job,cal,gen,n):
    prev=old.get("calendar",{})
    repair=old.get("repair",{})
    return bool(n and old.get("version")==VERSION and old.get("generation")==gen
        and old.get("eligible")==n and old.get("audited")==n
        and prev.get("expected_session")==cal["expected_session"]
        and prev.get("calendar_source")==cal.get("calendar_source")
        and prev.get("window_start","9999")<=cal["window_start"]
        and repair.get("status")=="DONE" and repair.get("pending")==0 and repair.get("unresolved")==0
        and old.get("freshness",{}).get("FRESH")==n
        and all(old.get(k)==0 for k in ("internal_missing_bars","trailing_missing_bars","invalid_bars"))
        and job.get("last_market_session")==cal["expected_session"] and not job.get("pending"))

def completed_attempts(old,job,retry,cal,gen,n):
    rep=old.get("repair",{})
    prev=old.get("calendar",{})
    return bool(n and old.get("version")==VERSION and old.get("generation")==gen and old.get("eligible")==n and old.get("audited")==n
        and old.get("audit_sessions")==cal.get("sessions") and old.get("audit_sessions")
        and prev.get("expected_session")==cal.get("expected_session") and prev.get("calendar_source")==cal.get("calendar_source")
        and retry.get("session")==cal.get("expected_session") and retry.get("generation")==gen
        and rep.get("status") in ("DONE","UNRESOLVED") and rep.get("pending")==0 and rep.get("attempted")==len(retry.get("attempted",[]))
        and job.get("market_health_session")==cal.get("expected_session") and not job.get("pending")
        and job.get("last_attempted_market_session")==cal.get("expected_session"))
def run_batch(s,stocks,day,*,limit=1000,budget=5*3600,workers=4):
    from . import pipeline
    deadline=time.monotonic()+budget;cal=calendar();session=cal["expected_session"]
    gen=s.get("jobs/universe-publish",{}).get("generation")
    old=s.get("jobs/market-health",{})
    job=s.get("jobs/collect-market",{})
    # A verified same-session clean snapshot needs no archive reads or writes.
    # Leading listing-date uncertainty is preserved, not asserted complete.
    if clean_session(old,job,cal,gen,len(stocks)):
        from .change_detection import skip_result
        return skip_result("collect-market",job,"SESSION_CURRENT_NO_KNOWN_GAPS",
            freshness=old["freshness"],history=old["history"],audit_id=old["audit_id"],initial_complete=job.get("initial_complete"),paused=False)
    # A new session resets retry eligibility, not historical initial attempts.
    retry=s.get("jobs/market-health-repair",{})
    # All eligible repairs for this session already attempted. Existing policy
    # retries unresolved names on the next completed session; no republish loop.
    if completed_attempts(old,job,retry,cal,gen,len(stocks)):
        from .change_detection import skip_result
        result=skip_result("collect-market",job,"SESSION_ATTEMPTS_COMPLETE",
            freshness=old["freshness"],history=old["history"],audit_id=old["audit_id"],initial_complete=job.get("initial_complete"),paused=False,
            unresolved=old["repair"].get("unresolved",0))
        if result["unresolved"]:result["status"]="SESSION_ATTEMPTS_COMPLETE"
        return result
    if retry.get("session")!=session or retry.get("generation")!=gen:
        retry=dict(session=session,generation=gen,attempted=[],outcomes={})
    seen=set(retry["attempted"]);attempted_initial=set(job.get("attempted_initial",[]))&set(stocks)
    rows=audit(s,stocks,cal)
    todo=[r for r in sorted(rows,key=lambda r:(repair_order(r),r.get("last") or "",r["id"])) if (priority(r)<3 or r["id"] not in attempted_initial) and r["id"] not in seen]
    # Publish a new session immediately, then one snapshot per completed batch.
    # No duplicate full audit response at the start of subsequent batches.
    summary=old if old.get("generation")==gen and old.get("calendar",{}).get("expected_session")==session and old.get("audit_id") else publish(s,stocks,cal,rows,old,dict(session=session,attempted=len(seen),pending=len(todo),status="AUDITED"))
    print(json.dumps(dict(stage="market_health_audit",summary={k:v for k,v in summary.items() if k!="calendar"})),flush=True)
    # The latest completed session may be today's session after close.
    cutoff=max(day,date.fromisoformat(session)+timedelta(days=1))
    processed=0;results=dict(job.get("results",{})) if job.get("market_health_session")==session else {}
    def repair_one(r):
        sid=r["id"]
        try:
            result=pipeline.market(s,stocks[sid],cutoff,force_full=r["freshness"] in ("MISSING","READ_ERROR") or r["history"]=="GAPS",expected_session=session,sessions=cal["sessions"])
            result=dict(result,status="OK" if result["last"]==session else "FAILED")
            if result["status"]!="OK":result["reason"]="latest session unavailable from provider"
        except (ValueError,RuntimeError,KeyError,TypeError,OSError,EOFError) as e:result=dict(status="FAILED",reason=str(e)[:160])
        return sid,result

    paused=False
    chunk=todo[:limit]
    # Distinct tickers, single shared source rate limiter, main-thread checkpoint.
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for pos in range(0,len(chunk),workers):
            if time.monotonic()>=deadline:break
            batch=list(pool.map(repair_one,chunk[pos:pos+workers]))
            for sid,result in batch:
                seen.add(sid);attempted_initial.add(sid);retry["outcomes"][sid]=result;results[sid]=result;processed+=1
            retry["attempted"]=sorted(seen)
            if processed%100<workers:s.put("jobs/market-health-repair",retry)
            if any("HTTP 429" in r.get("reason","") or "extended cooldown" in r.get("reason","") for _,r in batch):
                paused=True;break
    s.put("jobs/market-health-repair",retry)
    # Re-audit only changed archives, then publish the new verified detail set.
    rows=audit(s,stocks,cal,{r["id"]:r for r in rows})
    pending=[r["id"] for r in rows if (priority(r)<3 or r["id"] not in attempted_initial) and r["id"] not in seen]
    unresolved=sum(priority(r)<3 for r in rows)
    if s.get("jobs/universe-publish",{}).get("generation")!=gen:raise RuntimeError("universe changed during market audit")
    summary=publish(s,stocks,cal,rows,summary,dict(session=session,attempted=len(seen),pending=len(pending),unresolved=unresolved,retry_next_session=sum(priority(r)<3 and r["id"] in seen for r in rows),status="REPAIR_PENDING" if pending else "UNRESOLVED" if unresolved else "DONE"))
    job.update(mode="maintenance" if attempted_initial==set(stocks) else "initial",cycle=str(day),market_health_session=session,attempted_initial=sorted(attempted_initial),initial_complete=attempted_initial==set(stocks),pending=pending,results=results,last_attempted_market_session=session)
    # Do not call a mixed-date or failed collection an all-fresh session.
    if summary["freshness"].get("FRESH",0)==len(stocks):job["last_market_session"]=session
    s.put("jobs/collect-market",job)
    return dict(status="MARKET_HEALTH",processed=processed,pending=len(pending),freshness=summary["freshness"],history=summary["history"],audit_id=summary["audit_id"],initial_complete=job["initial_complete"],paused=paused)

def run(s,stocks,day,*,limit=1000,budget=5*3600,workers=4):
    """Drain all remaining batches within one bounded invocation."""
    deadline=time.monotonic()+budget
    total=0
    while True:
        result=run_batch(s,stocks,day,limit=limit,budget=max(0,deadline-time.monotonic()),workers=workers)
        total+=result["processed"]
        print(json.dumps(dict(stage="repair_batch",processed=total,pending=result["pending"],freshness=result["freshness"])),flush=True)
        if not result["pending"] or not result["processed"] or result.get("paused") or time.monotonic()>=deadline:
            return dict(result,processed=total)
