"""Persist independent fundamental and technical assessments for eligible stocks plus holdings/watchlist.
No orders, no top-N cut, no fabricated scenario probabilities."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from . import pipeline
from .analytics import profile,value_model
from .auto_valuation import MACRO
from .macro_inputs import load as load_macro
from .deep_valuation import model as deep_model,historical_context,VERSION as DEEP_VERSION
from .valuation_quality import share_unit_guard
from .issuer_research import collect as collect_research,VERSION as RESEARCH_VERSION
from .assumption_generation import generate as generate_assumptions,VERSION as ASSUMPTION_VERSION
from .valuation_extended import build_extended,returns,VERSION
from .valuation import margin_of_safety
from .supabase_state import SupabaseState
from .sources import yahoo_chart
from .market import normalize_chart
from .market_health import calendar,valid
from .incremental import latest_rows
from .object_storage import DB_LIMIT
from .ingestion import canonical
from .catalysts import triage
from .change_detection import code_identity,manifest_map,manifest_identity,news_and_configs,research_unchanged,skip_result,next_time_recheck
from .technical_valuation import assess_levels,VERSION as TECH_VERSION
SCOPE_VERSION="independent-valuation-v1"

def assess(s,sid,stock,screen,benchmark,day,session,macro,issuer_count,config=None,articles=None,market_rows=None,fact_rows=None):
    a=dict(stock_id=sid,ticker=stock.get("ticker"),profile=screen.get("profile") or profile(stock),core_rank=screen.get("core_rank"),tactical_rank=screen.get("tactical_rank"),status="UNRESOLVED",intrinsic_value=None,decision_ready=False,model_version=DEEP_VERSION,research_status="UNRESOLVED",scenario_probabilities=None,expected_return=None,margin_of_safety=None)
    try:
        cfg=config or {}
        articles=s.get("news/"+sid,[]) if articles is None else articles
        # Headlines are event candidates, not verified fundamental impacts.
        tagged=triage([x for x in articles if (day-timedelta(days=89)).isoformat()<=str(x.get("published",""))[:10]<=day.isoformat()])
        material=[x for x in tagged if x["materiality"]=="REVIEW"]
        a.update(news_count=len(tagged),catalyst_count=len(material),catalysts=sorted(material,key=lambda x:x.get("published") or "",reverse=True)[:10],news_assessment="HEADLINE_TRIAGE_ONLY",catalyst_adjustment=None)
        verified=cfg.get("catalyst_assessment") or {}
        if verified.get("verified") and verified.get("sources") and verified.get("as_of") and verified.get("thesis_impact"):
            a["verified_catalyst_assessment"]=verified
        market=(s.get("market/"+sid,[]) or []) if market_rows is None else market_rows
        facts=(s.get("financial/"+sid,[]) or []) if fact_rows is None else fact_rows
        a["next_time_recheck"]=next_time_recheck(day,[x for x in market if x["price_date"]<=session],facts,macro,cfg,benchmark)
        market=[x for x in latest_rows("yahoo_daily",market).values() if x["price_date"]<=session]
        price=max(market,key=lambda x:x["price_date"]) if market else {}
        a.update(price=price.get("close"),price_date=price.get("price_date"),expected_session=session,price_fresh=price.get("price_date")==session and valid(price))
        if not facts:raise ValueError("missing financial history")
        a["financial_context"]=historical_context(stock,a["profile"],facts,day)
        a["unit_quality"]=share_unit_guard(facts)
        if not cfg.get("deep_research"):
            r=cfg.get("_auto_research") or {}
            a["research_status"]="FORWARD_EVIDENCE_REQUIRED"
            cfg=dict(cfg,deep_research=generate_assumptions(stock,a["profile"],facts,market,day,issuer_count,cfg,r,macro))
            a["research_status"]="AUTO_ASSUMPTIONS_GENERATED"
        if not macro:raise ValueError("verified current macro snapshot unavailable")
        m=deep_model(stock,a["profile"],facts,market,benchmark,day,macro,issuer_count,cfg,cfg.get("_industry_context"))
        values=m["scenarios"]
        a.update(status="PROVISIONAL",research_status="AUTO_EVIDENCE_MODEL_BUILT" if cfg["deep_research"].get("origin")==ASSUMPTION_VERSION else "EVIDENCE_MODEL_BUILT",method=m["method"],scenarios=values,intrinsic_value=values["base"],model_inputs=m,sources=m["sources"],valuation_as_of=m.get("period_end"),valuation_input_status="evidence_based_material_driver_model")
        if a["price_fresh"] and a["price"] and a["price"]>0:
            a["margin_of_safety"]=margin_of_safety(values["base"],a["price"])
            a["intrinsic_value_upside"]=values["base"]/a["price"]-1
        try:a.update(returns(cfg,a["price"],session,a["price_date"] if a["price_fresh"] else None))
        except (ValueError,KeyError,TypeError) as e:a.update(return_status="UNRESOLVED",return_reason=str(e))
    except (ValueError,KeyError,TypeError,ZeroDivisionError,RuntimeError,OSError,EOFError) as e:
        a["reason"]=str(e)[:400]
        if "next_time_recheck" not in a:a["input_read_error"]=True
    return a

def assess_independent(s,sid,stock,screen,benchmark,day,cal,macro,issuer_count,config,articles,manifests):
    # One archive read per type. A failed financial read cannot block
    # technical analysis; a failed market read cannot erase fundamental inputs.
    source_errors={}
    source={}
    for kind in ("market","financial"):
        m=manifests.get(kind+"/"+sid)
        try:source[kind]=s.download(m) if m else []
        except (ValueError,KeyError,TypeError,RuntimeError,OSError,EOFError) as e:
            source[kind]=[];source_errors[kind]=str(e)[:160]
    try:
        tech=assess_levels(source["market"],cal["sessions"])
        if "market" in source_errors:tech.update(status="READ_ERROR",reason=source_errors["market"])
    except (ValueError,KeyError,TypeError,RuntimeError,OSError,EOFError,ZeroDivisionError) as e:
        tech=dict(version=TECH_VERSION,status="UNRESOLVED",reason=str(e)[:200],decision_ready=False)
    try:
        f=assess(s,sid,stock,screen,benchmark,day,cal["expected_session"],macro,issuer_count,config,articles,source["market"],source["financial"])
        if "financial" in source_errors and f["status"]!="PROVISIONAL":f["reason"]="financial archive read failed: "+source_errors["financial"]
    except (ValueError,KeyError,TypeError,RuntimeError,OSError,EOFError,ZeroDivisionError) as e:
        f=dict(stock_id=sid,ticker=stock.get("ticker"),status="UNRESOLVED",intrinsic_value=None,decision_ready=False,reason=str(e)[:400],input_read_error=True)
    f["fundamental_status"]=f["status"]
    f["technical_valuation"]=tech
    f["technical_status"]=tech["status"]
    f["scope_version"]=SCOPE_VERSION
    if source_errors:f.update(source_errors=source_errors,input_read_error=True)
    return f

def run(s,day):
    cycle=day.isoformat()
    pointer=s.get("jobs/screening-latest",{}) or {}
    previous=s.get("jobs/valuations-latest",{}) or {}
    oldjob=s.get("jobs/analyze",{}) or {}
    # Same date is not an unchanged-input signal. A newer engine or material
    # input fingerprint must be allowed to replace the daily snapshot atomically.
    if previous.get("cycle","")>cycle:raise RuntimeError("newer valuation cycle already published")
    rows=s.get("screening/latest",[]) if pointer.get("cycle") else []
    if pointer.get("cycle") and len(rows)!=pointer["count"]:raise RuntimeError("SCREEN readback mismatch")
    by_id={r["stock_id"]:r for r in rows}
    holdings=set(s.get("holdings",[]));watch=set(s.get("watchlist",[]))
    ranked={r["stock_id"] for r in rows if r.get("core") is not None}
    published=s.get("jobs/universe-publish",{})
    if published.get("status")!="complete":raise RuntimeError("universe publication incomplete")
    generation=published["generation"]
    universe=s.get("universe",[])
    eligible={r["id"] for r in universe if r.get("status")=="ELIGIBLE"}
    if not eligible:raise RuntimeError("empty eligible universe")
    ids=eligible|holdings|watch
    stocks={r["id"]:r for r in universe};stocks.update({r["id"]:r for r in s.get("portfolio_securities",[])})
    counts=Counter(r.get("cik") for r in universe if r.get("status")=="ELIGIBLE" and r.get("cik"))
    macro=load_macro(s,day)
    industry=s.get("jobs/config/industry_research",{}) or {}
    cal=calendar();session=cal["expected_session"]
    manifests=manifest_map(s,ids);identity=manifest_identity(manifests)
    news,configs=news_and_configs(s,ids,day)
    filing_refs={r["stock_id"]:r.get("research_sources") for r in s.rows("financials",{"select":"stock_id,research_sources:data->health->research_sources"},order="stock_id.asc") if r["stock_id"] in ids and r.get("research_sources")}
    configs={sid:dict(cfg,_industry_context=industry.get(str(stocks.get(sid,{}).get("sic") or ""),{})) for sid,cfg in configs.items()}
    # Reuse exact primary filing evidence from the latest published snapshot.
    prior_research={}
    if previous.get("cycle"):
        prior_research={r["stock_id"]:r["auto_research"] for r in s.rows("valuations",{"cycle":"eq."+previous["cycle"],"select":"stock_id,auto_research:data->auto_research"},order="stock_id.asc") if r.get("auto_research")}
    research_by_cik={}
    from threading import Lock
    research_lock=Lock()
    try:
        raw,url=yahoo_chart("SPY",5);benchmark=normalize_chart(raw,"SPY",url)["rows"]
    except (ValueError,KeyError,TypeError,RuntimeError,OSError,EOFError):
        benchmark=[]
    bench=[(x["price_date"],x.get("adjusted_close")) for x in benchmark if x["price_date"][:7]<day.isoformat()[:7]]
    rank_inputs=[(sid,{k:by_id.get(sid,{}).get(k) for k in ("profile","core_rank","tactical_rank")}) for sid in sorted(ids)]
    fingerprint=pipeline.digest([generation,session,day.isoformat()[:7],identity,rank_inputs,sorted(holdings),sorted(watch),
        [(sid,stocks.get(sid,{}),counts.get(stocks.get(sid,{}).get("cik"),0)) for sid in sorted(ids)],news,configs,filing_refs,macro,bench,RESEARCH_VERSION,ASSUMPTION_VERSION,DEEP_VERSION,TECH_VERSION,SCOPE_VERSION,
        code_identity("supabase_state.py","analyze_production.py","technical_valuation.py","auto_valuation.py","valuation_extended.py","valuation.py","analytics.py","catalysts.py","change_detection.py","deep_valuation.py","valuation_quality.py","macro_inputs.py","issuer_research.py","assumption_generation.py")])
    if macro and benchmark and not oldjob.get("research_fetch_errors") and oldjob.get("model_version")==DEEP_VERSION and previous.get("revision") and previous.get("revision")==oldjob.get("revision") and oldjob.get("scope_version")==SCOPE_VERSION and oldjob.get("attempted")==len(ids) and research_unchanged(oldjob,previous,fingerprint,day):
        return skip_result("analyze",oldjob,valued=oldjob.get("valued"),technical_valued=oldjob.get("technical_valued"),expected_session=session)
    # Prioritize holdings/watchlist and ranked names, but never cut the cohort.
    ordered=sorted(ids,key=lambda sid:(0 if sid in holdings else 1 if sid in watch else 2 if sid in ranked else 3,sid))
    output=[]
    def work(sid):
        st=stocks.get(sid,{})
        cfg=configs.get(sid,{}) or {}
        # Filing evidence is shared by issuer/accession. Lock only multi-listing
        # issuers; ordinary single listings fetch concurrently under SEC pacing.
        refs=filing_refs.get(sid,{})
        cik=st.get("cik")
        key=(str(cik),pipeline.digest(refs))
        if not cfg.get("deep_research") and refs:
            if counts.get(cik,0)>1:
                with research_lock:
                    if key not in research_by_cik:research_by_cik[key]=collect_research(refs,prior_research.get(sid),day)
                    research=research_by_cik[key]
            else:research=collect_research(refs,prior_research.get(sid),day)
            cfg=dict(cfg,_auto_research=research)
        r=assess_independent(s,sid,st,by_id.get(sid,{}),benchmark,day,cal,macro,counts.get(st.get("cik"),0),cfg,news[sid],manifests)
        r["model_version"]=DEEP_VERSION
        if refs:r["research_sources"]=refs
        if cfg.get("_auto_research"):r["auto_research"]=cfg["_auto_research"]
        return r
    with ThreadPoolExecutor(max_workers=6) as pool:
        for n,r in enumerate(pool.map(work,ordered),1):
            output.append(r)
            if n%1000==0:print(json.dumps(dict(stage="progress",assessed=n,target=len(ids),fundamental_valued=sum(x["intrinsic_value"] is not None for x in output),technical_valued=sum(x["technical_status"]=="PROVISIONAL_LEVELS" for x in output))),flush=True)
    if {r["stock_id"] for r in output}!=ids or len(output)!=len(ids):raise RuntimeError("ANALYZE coverage mismatch")
    if s.get("jobs/universe-publish",{}).get("generation")!=generation:raise RuntimeError("universe changed during analysis")
    # SCREEN changes do not cancel either valuation lane. Rank context can be
    # older and is explicitly dated; it is never an eligibility gate.
    rank_changed=s.get("jobs/screening-latest",{})!=pointer
    if s.api.capacity()["db_bytes"]+2*len(canonical(output))+8_000_000>=DB_LIMIT:raise RuntimeError("valuation snapshot exceeds conservative capacity")
    source_changed=manifest_identity(manifest_map(s,ids))!=identity
    read_errors=sum(bool(r.get("input_read_error")) for r in output)
    next_review=min((r.get("next_time_recheck",cycle) for r in output),default=cycle)
    result=dict(status="PUBLISHED_PROVISIONAL",cycle=cycle,screen_cycle=pointer.get("cycle"),screen_changed_during_run=rank_changed,
        expected_session=session,attempted=len(output),eligible=len(eligible),ranked_input=len(ranked&ids),holdings=len(holdings),watchlist=len(watch),
        scope_version=SCOPE_VERSION,fundamental_attempted=len(output),technical_attempted=len(output),
        valued=sum(r["intrinsic_value"] is not None for r in output),technical_valued=sum(r["technical_status"]=="PROVISIONAL_LEVELS" for r in output),
        statuses=dict(Counter(r["status"] for r in output)),technical_statuses=dict(Counter(r["technical_status"] for r in output)),
        methods=dict(Counter(r["method"] for r in output if r.get("method"))),
        unresolved_reasons=dict(Counter(r.get("reason","unknown") for r in output if r["status"]=="UNRESOLVED")),
        expected_return_available=sum(r.get("expected_return") is not None for r in output),decision_ready=False,model_version=DEEP_VERSION,technical_model_version=TECH_VERSION)
    result.update(research_fetch_errors=sum(bool((r.get("auto_research") or {}).get("errors")) for r in output),auto_assumption_version=ASSUMPTION_VERSION,filing_evidence_extracted=sum((r.get("auto_research") or {}).get("status")=="EXTRACTED_EVIDENCE" for r in output),deep_model_version=DEEP_VERSION,research_statuses=dict(Counter(r.get("research_status","UNRESOLVED") for r in output)),macro_verified=bool(macro),macro_as_of=macro.get("as_of"),input_fingerprint=None if source_changed or rank_changed or read_errors or not benchmark or not macro else fingerprint,input_read_errors=read_errors,next_time_recheck=next_review)
    revision=s.publish_analysis(output,result,generation,previous)
    result.update(revision=revision["revision"],published_at=revision["published_at"])
    print(json.dumps(result,sort_keys=True),flush=True)
    return result

def main():
    result=run(SupabaseState("analyze"),pipeline.today())
    if result.get("status")=="UP_TO_DATE":print(json.dumps(result,sort_keys=True),flush=True)
if __name__=="__main__":main()
