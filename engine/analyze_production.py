"""Persist provisional ANALYZE for every ranked stock plus holdings/watchlist.
No orders, no top-N cut, no fabricated scenario probabilities."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from . import pipeline
from .analytics import profile,value_model
from .auto_valuation import MACRO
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

def assess(s,sid,stock,screen,benchmark,day,session,macro,issuer_count,config=None,articles=None):
    a=dict(stock_id=sid,ticker=stock.get("ticker"),profile=screen.get("profile") or profile(stock),core_rank=screen.get("core_rank"),tactical_rank=screen.get("tactical_rank"),status="UNRESOLVED",intrinsic_value=None,decision_ready=False,model_version=VERSION,scenario_probabilities=None,expected_return=None,margin_of_safety=None)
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
        market=s.get("market/"+sid,[]) or []
        facts=s.get("financial/"+sid,[]) or []
        a["next_time_recheck"]=next_time_recheck(day,[x for x in market if x["price_date"]<=session],facts,macro,cfg,benchmark)
        market=[x for x in latest_rows("yahoo_daily",market).values() if x["price_date"]<=session]
        price=max(market,key=lambda x:x["price_date"]) if market else {}
        a.update(price=price.get("close"),price_date=price.get("price_date"),expected_session=session,price_fresh=price.get("price_date")==session and valid(price))
        provided=cfg if cfg.get("method") and cfg.get("scenarios") else None
        if provided:
            m=provided
        else:
            m=build_extended(stock,a["profile"],facts,market,benchmark,day,macro=macro,issuer_listings=issuer_count,config=cfg)
        values=value_model(m)
        a.update(status="PROVISIONAL",method=m["method"],scenarios=values,intrinsic_value=values["base"],model_inputs=m,sources=m["sources"],valuation_as_of=m.get("period_end"),valuation_input_status="provided_model" if provided else "automatic_model")
        if a["price_fresh"] and a["price"] and a["price"]>0:
            a["margin_of_safety"]=margin_of_safety(values["base"],a["price"])
            a["intrinsic_value_upside"]=values["base"]/a["price"]-1
        try:a.update(returns(cfg,a["price"],session,a["price_date"] if a["price_fresh"] else None))
        except (ValueError,KeyError,TypeError) as e:a.update(return_status="UNRESOLVED",return_reason=str(e))
    except (ValueError,KeyError,TypeError,ZeroDivisionError,RuntimeError,OSError,EOFError) as e:
        a["reason"]=str(e)[:400]
        if "next_time_recheck" not in a:a["input_read_error"]=True
    return a

def run(s,day):
    screen=s.get("jobs/screen",{})
    pointer=s.get("jobs/screening-latest",{})
    cycle=day.isoformat()
    previous=s.get("jobs/valuations-latest",{})
    oldjob=s.get("jobs/analyze",{})
    if previous.get("cycle")==cycle:
        return dict(status="ALREADY_PUBLISHED",cycle=cycle,count=previous.get("count"))
    if not pointer.get("cycle"):raise RuntimeError("no published SCREEN snapshot")
    rows=s.get("screening/latest",[])
    if len(rows)!=pointer["count"]:raise RuntimeError("SCREEN readback mismatch")
    by_id={r["stock_id"]:r for r in rows}
    holdings=set(s.get("holdings",[]));watch=set(s.get("watchlist",[]))
    ranked={r["stock_id"] for r in rows if r.get("core") is not None}
    ids=ranked|holdings|watch
    if not ids:raise RuntimeError("no ranked, held or watched securities")
    universe=s.get("universe",[])
    stocks={r["id"]:r for r in universe};stocks.update({r["id"]:r for r in s.get("portfolio_securities",[])})
    counts=Counter(r.get("cik") for r in universe if r.get("status")=="ELIGIBLE" and r.get("cik"))
    macro=s.get("jobs/config/valuation_macro",MACRO)
    session=calendar()["expected_session"]
    manifests=manifest_map(s,ids);identity=manifest_identity(manifests)
    news,configs=news_and_configs(s,ids,day)
    raw,url=yahoo_chart("SPY",5);benchmark=normalize_chart(raw,"SPY",url)["rows"]
    # Only completed-month adjusted closes feed beta; omit fetched_at and
    # intraday quotes, which would otherwise trigger meaningless rebuilds.
    bench=[(x["price_date"],x.get("adjusted_close")) for x in benchmark if x["price_date"][:7]<day.isoformat()[:7]]
    rank_inputs=[(sid,{k:by_id.get(sid,{}).get(k) for k in ("profile","core_rank","tactical_rank")}) for sid in sorted(ids)]
    generation=s.get("jobs/universe-publish",{}).get("generation")
    fingerprint=pipeline.digest([generation,session,day.isoformat()[:7],identity,rank_inputs,sorted(holdings),sorted(watch),
        [(sid,stocks.get(sid,{}),counts.get(stocks.get(sid,{}).get("cik"),0)) for sid in sorted(ids)],news,configs,macro,bench,VERSION,
        code_identity("analyze_production.py","auto_valuation.py","valuation_extended.py","valuation.py","analytics.py","catalysts.py","change_detection.py")])
    if oldjob.get("status")=="PUBLISHED_PROVISIONAL" and oldjob.get("attempted")==len(ids) and research_unchanged(oldjob,previous,fingerprint,day):
        return skip_result("analyze",oldjob,valued=oldjob.get("valued"),expected_session=session)
    output=[]
    # Same-date source snapshot per name; no dependency on all collectors complete.
    def work(sid):
        st=stocks.get(sid,{})
        try:
            cfg=configs.get(sid,{}) or {}
            return assess(s,sid,st,by_id.get(sid,{}),benchmark,day,session,macro,counts.get(st.get("cik"),0),cfg,news[sid])
        except (ValueError,KeyError,TypeError,RuntimeError,OSError) as e:
            return dict(stock_id=sid,ticker=st.get("ticker"),status="UNRESOLVED",intrinsic_value=None,decision_ready=False,reason=str(e)[:400],input_read_error=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for n,r in enumerate(pool.map(work,sorted(ids)),1):
            output.append(r)
            if n%1000==0:print(json.dumps(dict(stage="progress",assessed=n,target=len(ids))),flush=True)
    if {r["stock_id"] for r in output}!=ids or len(output)!=len(ids):raise RuntimeError("ANALYZE coverage mismatch")
    if s.get("jobs/screening-latest",{})!=pointer:raise RuntimeError("SCREEN changed during analysis; retry next cycle")
    if s.api.capacity()["db_bytes"]+2*len(canonical(output))+8_000_000>=DB_LIMIT:raise RuntimeError("valuation snapshot exceeds conservative capacity")
    source_changed=manifest_identity(manifest_map(s,ids))!=identity or s.get("jobs/universe-publish",{}).get("generation")!=generation
    read_errors=sum(bool(r.get("input_read_error")) for r in output)
    next_review=min((r.get("next_time_recheck",cycle) for r in output),default=cycle)
    s.put("valuations/"+cycle,output);s.put("valuations/latest",output)
    result=dict(status="PUBLISHED_PROVISIONAL",cycle=cycle,screen_cycle=pointer["cycle"],expected_session=session,attempted=len(output),ranked_input=len(ranked),holdings=len(holdings),watchlist=len(watch),valued=sum(r["intrinsic_value"] is not None for r in output),statuses=dict(Counter(r["status"] for r in output)),methods=dict(Counter(r["method"] for r in output if r.get("method"))),unresolved_reasons=dict(Counter(r.get("reason","unknown") for r in output if r["status"]=="UNRESOLVED")),expected_return_available=sum(r.get("expected_return") is not None for r in output),decision_ready=False,model_version=VERSION)
    result.update(input_fingerprint=None if source_changed or read_errors else fingerprint,input_read_errors=read_errors,next_time_recheck=next_review)
    s.put("jobs/analyze",result)
    print(json.dumps(result,sort_keys=True),flush=True)
    return result
def main():
    result=run(SupabaseState("analyze"),pipeline.today())
    if result.get("status") in ("UP_TO_DATE","ALREADY_PUBLISHED"):print(json.dumps(result,sort_keys=True),flush=True)
if __name__=="__main__":main()
