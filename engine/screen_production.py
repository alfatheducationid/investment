"""Scheduled, persisted PROVISIONAL screening, never a trade or approved signal."""
import json
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from . import pipeline
from .analytics import fundamentals,technical,profile,score_metrics
from .technical_rules_research import evaluate_scores,VERSION
from .scoring import TECH,rank,weighted
from .object_storage import DB_LIMIT
from .supabase_state import SupabaseState
from .ingestion import canonical
from .change_detection import code_identity,manifest_map,manifest_identity,research_unchanged,skip_result

MODEL="screen-provisional-v1"
METRICS_VERSION="annual-usd-adjusted-atr-v2"

def read_metrics(s,stock,manifests,prior=None,sessions=None,market_evidence=None):
    sid=stock["id"]; prior=prior or {}
    row=dict(stock_id=sid,ticker=stock["ticker"],sic=str(stock.get("sic") or ""),
             sector=stock.get("sector"),profile=profile(stock),data_errors={},
             source_hashes={},metrics_version=METRICS_VERSION,challenger_features={})
    for kind,field,fn in (("financial","fundamental_metrics",fundamentals),("market","technical_metrics",technical)):
        m=manifests.get(kind+"/"+sid)
        sha=m["payload_sha256"] if m else None
        row["source_hashes"][kind]=sha
        row[field]={}
        if kind=="market":
            row["recent_gap_count"]=None
            row["recent_check_session"]=sessions[-1] if sessions else None
        if not m:continue
        if kind=="market" and sessions and market_evidence:
            from .market_archive import compact_screen
            compact=compact_screen(market_evidence,m,sessions)
            if compact is not None:
                row[field],row["recent_gap_count"]=compact
                continue
        if (prior.get("metrics_version")==METRICS_VERSION and
            prior.get("source_hashes",{}).get(kind)==sha and not prior.get("data_errors",{}).get(kind)
            and isinstance(prior.get(field),dict)
            and (kind!="market" or not sessions or prior.get("recent_check_session")==sessions[-1])):
            row[field]=prior[field]
            if kind=="market":row["recent_gap_count"]=prior.get("recent_gap_count")
            continue
        try:
            source=s.download(m)
            row[field]=fn(source)
            if kind=="market" and sessions:
                from .market_health import valid
                from .incremental import latest_rows
                observed={k[0] for k,v in latest_rows("yahoo_daily",source).items() if valid(v)}
                row["recent_gap_count"]=sum(d not in observed for d in sessions[-201:])
        except (ValueError,KeyError,TypeError,RuntimeError,OSError,ZeroDivisionError,EOFError) as exc:
            # Collection can replace an archive after our manifest snapshot.
            # Retry once against the current verified manifest, never guess values.
            try:
                fresh=s.manifest(kind+"/"+sid)
                if not fresh:raise RuntimeError("archive missing")
                source=s.download(fresh)
                row[field]=fn(source);row["source_hashes"][kind]=fresh["payload_sha256"]
                if kind=="market" and sessions:
                    from .market_health import valid
                    from .incremental import latest_rows
                    observed={k[0] for k,v in latest_rows("yahoo_daily",source).items() if valid(v)}
                    row["recent_gap_count"]=sum(d not in observed for d in sessions[-201:])
            except (ValueError,KeyError,TypeError,RuntimeError,OSError,ZeroDivisionError,EOFError) as exc2:
                row["data_errors"][kind]=type(exc2).__name__
    row["source_dates"]=dict(financial_period=row["fundamental_metrics"].get("period_end"),market_date=row["technical_metrics"].get("price_date"))
    return row

def apply_ranking(rows,day,prior_by_id=None,expected_session=None):
    prior_by_id=prior_by_id or {}
    groups=defaultdict(list)
    for r in rows:
        t=r["technical_metrics"];d=t.get("price_date")
        if d and (d<day.isoformat() or d==expected_session) and not r["data_errors"].get("market") and (r.get("recent_gap_count") is None or r["recent_gap_count"]==0):
            groups[d].append(dict(stock_id=r["stock_id"],sic=r["sic"],sector=r["sector"],metrics=t))
    # Only one market-date cohort can receive comparable current-cycle ranks.
    # Use the most recent observed cohort, explicitly report its date/coverage.
    session=expected_session or max(groups,default=None)
    candidates=evaluate_scores(groups.get(session,[])) if session else {}
    score_metrics(rows,{})
    for r in rows:
        sid=r["stock_id"];t=r["technical_metrics"];f=r["fundamental"]
        prior=prior_by_id.get(sid,{})
        r["previous_scores"]={k:prior.get(k) for k in ("core","tactical","core_rank","tactical_rank")} if prior else None
        r.pop("technical_challenger",None)
        r.update(model_version=MODEL,technical_rule_version=VERSION,technical_rules_approved=False,
                 decision_ready=False,core=None,tactical=None,core_rank=None,tactical_rank=None,
                 technical=weighted({},TECH,minimum=7,shrink=False),technical_components={},
                 technical_status="INSUFFICIENT_DATA",atr_peer=None)
        c=candidates.get(sid)
        if c:
            r.update(technical=weighted(c["components"],TECH,minimum=7,shrink=False),
                technical_components=c["components"],technical_status="PROVISIONAL_CANDIDATE",atr_peer=c["atr_peer"])
        elif t and t.get("price_date")!=session:
            r["technical_status"]="STALE_MARKET_COHORT"
        elif t and r.get("recent_gap_count"):
            r["technical_status"]="RECENT_MARKET_GAPS"
        elif t:
            r["technical_status"]="INSUFFICIENT_TECHNICAL_PEERS"
        r["expected_market_session"]=session
        r["price_freshness"]="FRESH" if t.get("price_date")==session and session else "STALE" if t.get("price_date") else "MISSING"
        r["entry_price_usable"]=False # all current research remains provisional
        F,T=f["score"],r["technical"]["score"]
        if r["data_errors"].get("market") or r["data_errors"].get("financial"):
            r["status"]="collection_read_error"
        elif F is None:
            r["status"]="insufficient_fundamental"
        elif T is None:
            r["status"]="insufficient_technical"
        else:
            r.update(core=.8*F+.2*T,tactical=.3*F+.7*T,status="scored_provisional")
        # Old annual data remain explicitly dated, not assumed current.
        period=r["source_dates"]["financial_period"]
        r["financial_age_days"]=(day-date.fromisoformat(period)).days if period else None
        r["market_age_days"]=(day-date.fromisoformat(t["price_date"])).days if t.get("price_date") else None
    rank(rows)
    statuses=dict(Counter(r["status"] for r in rows))
    return dict(attempted=len(rows),ranked=statuses.get("scored_provisional",0),statuses=statuses,
       valid_fundamental=sum(r["fundamental"]["score"] is not None for r in rows),
       valid_technical=sum(r["technical"]["score"] is not None for r in rows),
       market_session=session,market_date_counts={k:len(v) for k,v in sorted(groups.items())},
       decision_ready=False,technical_rules_approved=False,model_version=MODEL)

def run(s,day):
    cycle=day.isoformat();published=s.get("jobs/universe-publish",{})
    if published.get("status")!="complete":raise RuntimeError("universe publication incomplete")
    generation=published["generation"]
    previous=s.get("jobs/screening-latest",{})
    oldjob=s.get("jobs/screen",{})
    # Never overwrite a published daily cycle. Recover checkpoint if pointer
    # was committed just before an interruption. New dates retain rank history.
    if previous.get("cycle")==cycle:
        prior=s.get("screening/latest",[])
        if len(prior)!=previous["count"]:raise RuntimeError("published screening count mismatch")
        if oldjob.get("cycle")!=cycle:
            recovered=dict(cycle=cycle,assessment_complete=True,initial_complete=False,
                attempted=len(prior),ranked=sum(r.get("core") is not None for r in prior),
                provisional_ready=any(r.get("core") is not None for r in prior),
                statuses=dict(Counter(r["status"] for r in prior)),decision_ready=False,model_version=MODEL)
            s.put("jobs/screen",recovered)
        return dict(status="ALREADY_PUBLISHED",cycle=cycle,count=len(prior))
    stocks=pipeline.eligible(s)
    if not stocks:raise RuntimeError("empty eligible universe")
    manifests=manifest_map(s,stocks)
    from .market_health import calendar
    cal=calendar()
    identity=manifest_identity(manifests)
    fingerprint=pipeline.digest([generation,sorted(stocks),identity,cal["expected_session"],MODEL,METRICS_VERSION,VERSION,
        code_identity("screen_production.py","analytics.py","scoring.py","technical_rules_research.py","market_health.py","incremental.py")])
    if oldjob.get("assessment_complete") and oldjob.get("attempted")==len(stocks) and research_unchanged(oldjob,previous,fingerprint):
        return skip_result("screen",oldjob,ranked=oldjob.get("ranked"),market_session=cal["expected_session"])
    prior={r["stock_id"]:r for r in s.get("screening/latest",[])}
    rows=[]
    market_evidence=s.market_evidence_map(manifests) if hasattr(s,"market_evidence_map") else {}
    # Limited concurrent archive reads, no source refetch, no API write from workers.
    with ThreadPoolExecutor(max_workers=6) as pool:
        for n,r in enumerate(pool.map(lambda st:read_metrics(s,st,manifests,prior.get(st["id"]),cal["sessions"],market_evidence.get(st["id"])),stocks.values()),1):
            rows.append(r)
            if n%1000==0:print(json.dumps(dict(stage="progress",attempted=n,eligible=len(stocks))),flush=True)
    if len(rows)!=len(stocks) or {r["stock_id"] for r in rows}!=set(stocks):raise RuntimeError("screen coverage mismatch")
    result=apply_ranking(rows,day,prior,expected_session=cal["expected_session"])
    # Do not bless a mixed-source run as a reusable input snapshot.
    read_errors=sum(bool(r["data_errors"]) for r in rows)
    source_changed=any(r["source_hashes"].get(k)!=(manifests.get(k+"/"+r["stock_id"]) or {}).get("payload_sha256") for r in rows for k in ("market","financial"))
    result.update(cycle=cycle,universe_generation=generation,assessment_complete=True,
      input_fingerprint=None if source_changed or read_errors else fingerprint,input_read_errors=read_errors,
      # Existing approved model gate stays false; provisional consumers use
      # provisional_ready explicitly instead of treating candidate as approved.
      initial_complete=False,provisional_ready=result["ranked"]>0,
      collection_initial_complete={k:bool(s.get("jobs/"+k,{}).get("initial_complete")) for k in ("collect-market","collect-financial")})
    current=s.get("jobs/universe-publish",{})
    if current.get("status")!="complete" or current.get("generation")!=generation:raise RuntimeError("universe changed during screening; retry next cycle")
    capacity=s.api.capacity()
    estimate=2*len(canonical(rows))+8_000_000
    if capacity["db_bytes"]+estimate>=DB_LIMIT:raise RuntimeError("screening snapshot exceeds conservative DB capacity budget")
    # Existing adapter writes full daily rows then verifies IDs before latest pointer.
    s.put("screening/"+cycle,rows)
    s.put("screening/latest",rows)
    s.put("jobs/screen",result)
    print(json.dumps(dict(status="PUBLISHED_PROVISIONAL",**result),sort_keys=True),flush=True)
    return result

def main():
    from .egress_budget import run_budgeted
    s=SupabaseState("screen")
    result=run_budgeted(s,lambda:run(s,pipeline.today()))
    if result.get("status") in ("UP_TO_DATE","ALREADY_PUBLISHED","PAUSED_BUDGET"):print(json.dumps(result,sort_keys=True),flush=True)
if __name__=="__main__":main()
