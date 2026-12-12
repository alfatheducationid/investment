"""Offline scenario model. Production aggregate inputs are 12 Dec 2026
read-only observations, not secrets or ticker-level data. Assumptions explicit.
Run via unit tests; no network, no trading, no historical backtest.
"""
import gzip,json,unittest
from engine.ingestion import canonical
from engine.market_archive import build,pack,root_count,evidence
from engine.financial_evidence import build as financial_proof
from engine.smoke import facts
from test_partitioned_egress import fixture,DAY,ST

N=5146;FIN=5066;SESSIONS=22;DAYS=30
MARKET=156_333_420;FINANCIAL=43_876_119
FIN_JSON=30_423_047;UNIVERSE_JSON=8_300_201;SCREEN_JSON=12_247_569;NEWS_JSON=28_910_828
def estimate():
    rows,ss=fixture();root=build(rows,DAY,lambda p:pack(p,"cold",len(p))[0])
    m,_=pack(root,"v3/market/a/root",root_count(root))
    proof=evidence(root,ss,m["payload_sha256"])
    financial=financial_proof(ST,facts(1),DAY,"fixture")
    full=len(gzip.compress(canonical(rows),mtime=0))
    root_bytes=m["compressed_bytes"]
    cold_bytes=root["cold"]["compressed_bytes"]
    # Scale fixture compressed ratios by observed average legacy archive size.
    hot_scaled=MARKET/N*root_bytes/full
    cold_scaled=MARKET/N*cold_bytes/full
    screen_proof=len(canonical({k:proof[k] for k in ("code","hash","session","coverage_start","good_days","technical")}))
    analyze_proof=len(canonical({k:proof[k] for k in ("code","hash","session","coverage_start","latest","calendar_hash","levels","market_sample")}))
    fact_proof=max(3000,len(canonical(financial))) # 3 KB lower bound for this scenario, not a live measurement
    # Current production averages for database payloads. Add explicit proxy
    # estimates for smaller manifests, status/ledger reads, and dashboards.
    db={
        "eligible_metadata":UNIVERSE_JSON*(SESSIONS*3+DAYS*2),
        "financial_rows":(FIN_JSON+FIN*fact_proof)*DAYS,
        "screen_prior":SCREEN_JSON*SESSIONS,
        "news_for_analyze":NEWS_JSON*SESSIONS,
        "news_id_reads":79_100*60*DAYS,
        "compact_screen":N*screen_proof*SESSIONS,
        "compact_analyze":(N*analyze_proof+FIN*fact_proof)*SESSIONS,
        "manifests_and_checkpoint_gets":400_000_000,
        "dashboard_and_other":300_000_000,
    }
    db_total=sum(db.values())
    def scenario(hit,rest_ratio,repair_rate,financial_fallback,deep_rate,first_month=False):
        # Root read old and readback new, one cold compaction/month.
        # A repair adds a cold read and verified replacement cold read.
        old=hot_scaled*N*SESSIONS+cold_scaled*N*(1+SESSIONS*repair_rate)
        new=hot_scaled*N*SESSIONS+cold_scaled*N*(1+SESSIONS*repair_rate)
        # Conservative full data fallback for analysis and filing evidence.
        extra=FINANCIAL*DAYS*financial_fallback+(MARKET+FINANCIAL)*SESSIONS*deep_rate
        migration=(MARKET+cold_scaled*N+FINANCIAL) if first_month else 0
        cached=old*hit
        uncached=old*(1-hit)+new+extra+migration+db_total*rest_ratio
        return dict(uncached_GB=round(uncached/1e9,3),cached_GB=round(cached/1e9,3),
            total_GB=round((uncached+cached)/1e9,3),target_pass=uncached<=4e9 and cached<=4e9,
            old_object_hit_assumption=hit,rest_wire_ratio_assumption=rest_ratio,repair_rate=repair_rate,
            financial_fallback=financial_fallback,deep_rate=deep_rate,first_month=first_month)
    return dict(fixture_bytes=dict(legacy=full,root=root_bytes,cold=cold_bytes,screen_proof=screen_proof,analyze_proof=analyze_proof,financial_proof=len(canonical(financial))),
        database_uncompressed_GB=round(db_total/1e9,3),db_breakdown_GB={k:round(v/1e9,3) for k,v in db.items()},
        scenarios={"optimistic":scenario(.64,.35,.02,.05,.03),"conservative":scenario(.64,1,.02,.20,.05),
            "stress":scenario(0,1,.10,.40,.10),"migration":scenario(.64,.35,.02,.05,.03,True)})
class Simulation(unittest.TestCase):
    def test_monthly_scenarios(self):
        r=estimate()
        print("EGRESS_SIMULATION "+json.dumps(r,sort_keys=True),flush=True)
        self.assertLess(r["fixture_bytes"]["root"],r["fixture_bytes"]["legacy"])
        self.assertGreater(r["scenarios"]["stress"]["uncached_GB"],r["scenarios"]["optimistic"]["uncached_GB"])
        self.assertGreater(r["scenarios"]["migration"]["uncached_GB"],r["scenarios"]["optimistic"]["uncached_GB"])
        # Do not assert the budget passes: the release gate consumes the
        # scenario result. A green test is not a green billing budget.
