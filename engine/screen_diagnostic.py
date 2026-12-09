"""Read-only coverage assessment across the entire eligible universe.
No production ranks, config, job or valuation writes. Candidate is unapproved.
"""
import json
from collections import Counter,defaultdict
from . import pipeline
from .analytics import build_metrics,score_metrics,PROFILES
from .technical_rules_research import evaluate_scores
from .scoring import TECH
from .supabase_state import SupabaseState
class Snapshot:
    def __init__(self,s,manifests):
        self.s=s;self.manifests=manifests
    def get(self,key,default=None):
        m=self.manifests.get(key)
        return self.s.download(m) if m else default
def summarize(data):
    by_date=defaultdict(list)
    for r in data:
        t=r["technical_metrics"]
        if t.get("price_date") and not r["data_errors"].get("market"):
            by_date[t["price_date"]].append(dict(stock_id=r["stock_id"],sic=r["sic"],sector=r["sector"],metrics=t))
    # Use only the most recent observed market date for comparable candidate scores.
    # Other dates remain visible as coverage gaps, never mixed into current rank.
    latest=max(by_date,default=None)
    scores=evaluate_scores(by_date[latest]) if latest else {}
    score_metrics(data,{})
    profiles=defaultdict(Counter);missing=Counter();read_errors=Counter()
    for r in data:
        p=profiles[r["profile"] or "unresolved"];p["attempted"]+=1
        f=r["fundamental"]
        if f["score"] is not None and not r["data_errors"].get("financial"):p["fundamental_available"]+=1
        if r["stock_id"] in scores:p["candidate_technical_available"]+=1
        if f["score"] is not None and r["stock_id"] in scores and not (r["data_errors"].get("financial") or r["data_errors"].get("market")):p["both_available"]+=1
        missing.update(f.get("missing",[]));read_errors.update(r["data_errors"])
    return dict(assessed=len(data),market_date=latest,market_date_counts={k:len(v) for k,v in sorted(by_date.items())},fundamental_available=sum(p["fundamental_available"] for p in profiles.values()),candidate_technical_available=len(scores),both_available=sum(p["both_available"] for p in profiles.values()),profiles={k:dict(v) for k,v in profiles.items()},missing_fundamental_components=dict(missing),read_errors=dict(read_errors))
def main():
    s=SupabaseState("screen-diagnostic")
    stocks=pipeline.eligible(s)
    m=s.rows("raw_storage_manifest",{"select":"state_key,stock_id,object_path,payload_sha256,compressed_bytes,record_count"},order="state_key.asc")
    manifests={r["state_key"]:r for r in m if r["stock_id"] in stocks and r["state_key"] in ("market/"+r["stock_id"],"financial/"+r["stock_id"])}
    print(json.dumps(dict(stage="snapshot",eligible=len(stocks),market=sum(k.startswith("market/") for k in manifests),financial=sum(k.startswith("financial/") for k in manifests))),flush=True)
    rows=[];view=Snapshot(s,manifests)
    # Process every name. Progress logging is not a batch-size cap.
    for n,(sid,r) in enumerate(stocks.items(),1):
        rows.extend(build_metrics(view,{sid:r}))
        if n%1000==0:print(json.dumps(dict(stage="progress",assessed=n,eligible=len(stocks))),flush=True)
    print(json.dumps(dict(status="RESEARCH_ONLY",official_ranks_published=0,**summarize(rows)),sort_keys=True),flush=True)
if __name__=="__main__":main()
