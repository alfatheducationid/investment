"""Resume existing real collector pilot only, not SCREEN/ANALYZE.
Existing writer lock prevents concurrent archive writes.
"""
import json
from collections import Counter
from . import pipeline
from .supabase_state import SupabaseState
from .collection_release import pilot_gate,verify,run
def main():
    s=SupabaseState("universe");day=pipeline.today()
    classification=s.get("jobs/universe-classification",{})
    if classification.get("classification_version")!=pipeline.ELIGIBILITY_VERSION:
        result=pipeline.ensure_classification(s);print(json.dumps(dict(universe=result)),flush=True)
    stocks=pipeline.eligible(s)
    p=s.get("jobs/live100",{})
    if len(p.get("cohort",[]))!=100:raise RuntimeError("existing pilot cohort missing")
    if not set(p["cohort"]).issubset(stocks):raise RuntimeError("pilot contains no longer eligible security; investigate before release")
    p["complete"]=False
    for sid in p["cohort"]:
        r=stocks[sid];result=p["results"].setdefault(sid,{})
        for name,fn in (("market",pipeline.market),("financial",pipeline.financial),("news",pipeline.collect_news)):
            if result.get(name,{}).get("status")=="OK":continue
            try:result[name]=dict(fn(s,r,day),status="OK")
            except (RuntimeError,ValueError,KeyError,OSError) as exc:result[name]={"status":"FAILED","reason":str(exc)[:160]}
            s.put("jobs/live100",p)
    p["coverage"]={k:dict(Counter(x[k]["status"] for x in p["results"].values())) for k in ("market","financial","news")}
    p["complete"]=True
    s.put("jobs/live100",p)
    gate=pilot_gate(p)
    print(json.dumps(dict(coverage=p["coverage"],gate=gate)),flush=True)
    if gate!="PASS":raise RuntimeError(gate)
    # Verify actual persistent data and replay now. Do not set RELEASED until
    # the existing coordinator has completed its own gate and capacity check.
    report=verify(s,p,day)
    generation=s.get("jobs/universe-publish",{})["generation"]
    s.put("jobs/collection-verification",dict(status="PASS",day=day.isoformat(),report=report,classification_version=pipeline.ELIGIBILITY_VERSION,generation=generation,cohort=p["cohort"]))
    print(json.dumps(dict(incremental_verification="PASS",sample=len(report))),flush=True)
    # Release and start the first production batch in the same existing TEST job.
    run(s,day,budget=48*60)
if __name__=="__main__":main()
