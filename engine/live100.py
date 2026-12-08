"""Full universe, then real 100-name pilot; global production gates untouched."""
import json,tempfile
from collections import Counter
from . import pipeline
from .supabase_state import SupabaseState
from .analytics import screen,analyze
from .news import collect_news
def main():
    s=SupabaseState("universe");day=pipeline.today()
    if not s.get("universe"):
        print(json.dumps({"universe":pipeline.universe(s)}),flush=True)
    else:print(json.dumps({"universe_reused":True,"count":len(s.get("universe"))}),flush=True)
    allstocks=pipeline.eligible(s)
    if len(allstocks)<100:raise RuntimeError("full universe has fewer than 100 eligible names")
    job=s.get("jobs/live100",{})
    if not job:
        # Pilot only; no cap on production universe.
        cohort=sorted(allstocks,key=lambda k:(allstocks[k]["ticker"],k))[:100]
        job={"cohort":cohort,"results":{},"complete":False,"day":day.isoformat()}
        s.put("jobs/live100",job)
    cohort=job["cohort"]
    for sid in cohort:
        if sid in job["results"]:continue
        r=allstocks[sid];result={}
        for name,fn in (("market",pipeline.market),("financial",pipeline.financial),("news",collect_news)):
            try:result[name]=dict(fn(s,r,day),status="OK")
            except (ValueError,RuntimeError,KeyError,OSError) as e:result[name]={"status":"FAILED","reason":str(e)[:140]}
        job["results"][sid]=result;s.put("jobs/live100",job)
        if len(job["results"])%10==0:print(json.dumps({"pilot_attempted":len(job["results"]),"target":100}),flush=True)
    # Analysis of pilot cohort only, with no writes to global rank/cycle or gate.
    with tempfile.TemporaryDirectory() as tmp:
        local=pipeline.State(tmp)
        local.put("universe",[allstocks[sid] for sid in cohort])
        for sid in cohort:
            for kind in ("market","financial","news"):
                local.put(kind+"/"+sid,s.get(kind+"/"+sid,[]))
        for k in ("collect-market","collect-financial"):local.put("jobs/"+k,{"initial_complete":True,"pilot_only":True})
        curves=s.get("approved_technical_curves",{})
        if curves:local.put("approved_technical_curves",curves)
        for sid in cohort:
            m=s.get("valuation_inputs/"+sid,{})
            if m:local.put("valuation_inputs/"+sid,m)
        # Explicit pilot assessment cohort, not synthetic holdings in Supabase.
        local.put("watchlist",cohort)
        scr=screen(local,day);val=analyze(local,day)
        job["screen"]=scr;job["analyze"]=val
        job["screen_results"]=local.get("screening/latest")
        job["valuation_results"]=[{k:v for k,v in x.items() if k!="news"} for x in local.get("valuations/latest")]
    job["complete"]=True
    job["coverage"]={k:dict(Counter(x[k]["status"] for x in job["results"].values())) for k in ("market","financial","news")}
    job["production_ready"]=False
    s.put("jobs/live100",job)
    print(json.dumps({k:job[k] for k in ("complete","coverage","screen","analyze","production_ready")}),flush=True)
if __name__=="__main__":main()
