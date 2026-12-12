"""Conservative per-stage monthly response-byte accounting.
Not the provider's billing meter. Disabled until an explicit billing cycle
and verified baseline are supplied; no new tables and no automatic charges.
"""
from threading import Lock
import os,json
CLASSES=("uncached","cached")
# Separate budgets per cache class, decimal bytes, 1 GB reserve per class.
CAPS={"collect-market":1_500_000_000,"collect-financial":500_000_000,"collect-news":200_000_000,
      "screen":500_000_000,"analyze":500_000_000,"universe":100_000_000}
RESERVATION={"collect-market":180_000_000,"collect-financial":80_000_000,"collect-news":50_000_000,
      "screen":70_000_000,"analyze":90_000_000,"universe":50_000_000}
class BudgetPause(BaseException):
    """Intentionally bypass per-ticker failure catches; keep last checkpoint."""
class Meter:
    def __init__(self):
        self.lock=Lock();self.bytes={k:0 for k in CLASSES};self.cap=None
    def observe(self,n,cache_status=""):
        # Only confirmed HIT is charged to cached; unknown/revalidated treated
        # as uncached conservatively until official billing reconciliation.
        k="cached" if str(cache_status).upper()=="HIT" else "uncached"
        with self.lock:self.bytes[k]+=max(0,int(n))
    def snapshot(self):
        with self.lock:return dict(self.bytes)
    def permit(self):
        with self.lock:
            if self.cap and any(self.bytes[k]>=self.cap[k] for k in CLASSES):
                raise BudgetPause("stage egress reservation exhausted")
def reservation(stage,ledger,cycle):
    caps=CAPS[stage]
    # A killed invocation's outstanding reservation is conservatively spent.
    prior=ledger if ledger.get("cycle")==cycle else {}
    used={k:int(prior.get("used",{}).get(k,0))+int(prior.get("reserved",{}).get(k,0)) for k in CLASSES}
    res={k:max(0,min(RESERVATION[stage],caps-used[k])) for k in CLASSES}
    return used,res
def run_budgeted(s,fn):
    meter=s.api.egress_meter;stage=s.stage
    if os.environ.get("EGRESS_BUDGET_ENABLED")!="1":
        try:return fn()
        finally:print(json.dumps(dict(stage="egress_measurement",workflow=stage,bytes=meter.snapshot(),guard=False)),flush=True)
    cycle=os.environ.get("EGRESS_CYCLE_ID")
    if not cycle or stage not in CAPS:raise RuntimeError("explicit billing cycle and supported stage required")
    key="jobs/egress-budget-"+stage
    ledger=s.get(key,{})
    # Require a baseline written for the current provider billing cycle;
    # never silently reset to zero on an already-used month.
    if ledger.get("cycle")!=cycle or not ledger.get("baseline_verified"):
        return dict(status="PAUSED_BUDGET",stage=stage,reason="billing baseline not verified")
    used,res=reservation(stage,ledger,cycle)
    if not all(res.values()):return dict(status="PAUSED_BUDGET",stage=stage,reason="monthly stage budget exhausted")
    s.put(key,dict(cycle=cycle,baseline_verified=True,used=used,reserved=res))
    meter.cap=res
    outcome=None
    try:
        outcome=fn()
        return outcome
    except BudgetPause as e:
        outcome=dict(status="PAUSED_BUDGET",stage=stage,reason=str(e))
        return outcome
    finally:
        meter.cap=None
        measured=meter.snapshot()
        s.put(key,dict(cycle=cycle,baseline_verified=True,used={k:used[k]+measured[k] for k in CLASSES},
            reserved={k:0 for k in CLASSES},last_status=(outcome or {}).get("status","INTERRUPTED")))
        print(json.dumps(dict(stage="egress_measurement",workflow=stage,bytes=measured,guard=True)),flush=True)
