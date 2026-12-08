"""Read-only pilot; aggregate outputs only."""
import argparse,json
from collections import Counter
from .db import DB
from .scoring import score_row,rank

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--cycle",type=int,default=1)
    p.add_argument("--limit",type=int,default=10)
    p.add_argument("--full",action="store_true")
    a=p.parse_args()
    if a.cycle<=0 or a.limit<=0:
        p.error("positive cycle and limit required")
    seen=set()
    results=[]
    mismatches=0
    for row in DB().screening(a.cycle,None if a.full else a.limit):
        if row["stock_id"] in seen:
            raise RuntimeError("duplicate stock in cycle")
        seen.add(row["stock_id"])
        r=score_row(row)
        results.append(r)
        if r["core"] is not None and row["core_score"] is not None:
            mismatches+=abs(r["core"]-float(row["core_score"]))>.01
    if a.full:
        rank(results)
    print(json.dumps(dict(mode="read_only_replay",rows_read=len(results),statuses=dict(Counter(r["status"] for r in results)),core_mismatches=mismatches,eligible_universe_verified=False,persisted=False,production_ready=False)))
    if not results:
        raise SystemExit("no screening records found")

if __name__=="__main__":
    main()
