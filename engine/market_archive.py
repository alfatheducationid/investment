"""Candidate v3 market archive: verified cold base + bounded hot versions.
A manifest names the root object, whose digest commits to the cold digest and
hot payload. Full readers reconstruct original version order. No new tables.
"""
from datetime import date,timedelta
from hashlib import sha256
from functools import lru_cache
import gzip,json
from .ingestion import canonical
from .incremental import latest_rows,delta,active_rows
from .history_policy import years_before
from .market_health import valid,describe
from .analytics import technical
from .technical_valuation import assess_levels
from .auto_valuation import number

FORMAT="market-partition-v3"
HOT_DATES=252

def is_partitioned(m):
    return bool(m and m.get("object_path","").startswith("v3/market/") and "/root/" in m["object_path"])

def pack(value,path,count):
    raw=canonical(value);digest=sha256(raw).hexdigest();blob=gzip.compress(raw,mtime=0)
    return dict(object_path=path+"/"+digest+".json.gz",payload_sha256=digest,compressed_bytes=len(blob),record_count=count),blob

def unpack(m,blob):
    raw=gzip.decompress(blob)
    if len(blob)!=m["compressed_bytes"] or sha256(raw).hexdigest()!=m["payload_sha256"]:
        raise RuntimeError("partition integrity mismatch")
    return json.loads(raw)

def bounds(day):
    return years_before(day,5).isoformat(),day.isoformat()

def monthly(rows):
    out={}
    for x in sorted(rows,key=lambda r:r["price_date"]):
        d=x["price_date"];p=x.get("adjusted_close")
        if number(p) and p>0:out[d[:7]]=dict(price_date=d,adjusted_close=p)
    return out

def cold_meta(pairs):
    counts={};last={}
    for n,r in pairs:
        d=r["price_date"];counts[d]=counts.get(d,0)+1;last[d]=r
    return [[d,counts[d],int(valid(last[d]))] for d in sorted(counts)],list(monthly([r for _,r in pairs]).values())

def root_count(root):
    return len(root["hot"])+sum(n for d,n,v in root["cold_dates"] if root["start"]<=d<root["cutoff"])

def build(rows,day,cold_write):
    # Ordinals preserve the exact version order even when dates were revised.
    rows=active_rows("yahoo_daily",rows,day)
    dates=sorted({x["price_date"] for x in rows})
    hot_start=min(dates[-HOT_DATES:] or [day.isoformat()])
    # A 1-month incremental provider request can never touch cold dates.
    hot_start=min(hot_start,(day-timedelta(days=45)).isoformat())
    cold=[];hot=[]
    for n,r in enumerate(rows):
        (cold if r["price_date"]<hot_start else hot).append([n,r])
    desc=cold_write(cold) if cold else None
    ds,months=cold_meta(cold)
    start,cutoff=bounds(day)
    return dict(format=FORMAT,start=start,cutoff=cutoff,hot_start=hot_start,
        compacted_month=cutoff[:7],next_ordinal=len(rows),cold=desc,cold_dates=ds,
        cold_months=months,hot=hot)

def validate_root(root,m=None):
    if root.get("format")!=FORMAT:raise RuntimeError("unknown partition format")
    if not root["start"]<root["cutoff"] or root["hot_start"]>root["cutoff"]:raise RuntimeError("invalid root bounds")
    date.fromisoformat(root["start"]);date.fromisoformat(root["cutoff"])
    if bool(root["cold_dates"])!=bool(root["cold"]):raise RuntimeError("cold descriptor mismatch")
    ds=root["cold_dates"]
    if [r[0] for r in ds]!=sorted(set(r[0] for r in ds)) or any(d>=root["hot_start"] or n<1 or v not in (0,1) for d,n,v in ds):raise RuntimeError("invalid cold date evidence")
    if root["cold"] and sum(n for _,n,_ in ds)!=root["cold"]["record_count"]:raise RuntimeError("cold count mismatch")
    if any(r["price_date"]<root["hot_start"] or not root["start"]<=r["price_date"]<root["cutoff"] for _,r in root["hot"]):raise RuntimeError("hot row out of bounds")
    ords=[i for i,_ in root["hot"]]
    if ords!=sorted(set(ords)) or any(i<0 or i>=root["next_ordinal"] for i in ords):raise RuntimeError("hot ordinal mismatch")
    if m is not None and root_count(root)!=m["record_count"]:raise RuntimeError("root logical count mismatch")
    return root

def reconstruct(root,cold_read):
    validate_root(root)
    cold=cold_read(root["cold"]) if root["cold"] else []
    if cold_meta(cold)!=(root["cold_dates"],root["cold_months"]):raise RuntimeError("cold evidence mismatch")
    combined=sorted(cold+root["hot"],key=lambda p:p[0])
    ords=[n for n,_ in combined]
    if len(ords)!=len(set(ords)) or any(n<0 or n>=root["next_ordinal"] for n in ords):raise RuntimeError("archive ordinal mismatch")
    rows=[r for _,r in combined if root["start"]<=r["price_date"]<root["cutoff"]]
    if len(rows)!=root_count(root):raise RuntimeError("archive logical count mismatch")
    return rows

def incremental(root,incoming,day):
    """Return new root + count, or None when full reconciliation is required."""
    validate_root(root)
    start,cutoff=bounds(day)
    if cutoff<root["cutoff"] or cutoff[:7]!=root["compacted_month"]:return None
    if any(x["price_date"]<root["hot_start"] for x in incoming):return None
    old=[x for _,x in root["hot"]]
    known=latest_rows("yahoo_daily",old)
    if not known or max(k[0] for k in known)<(day-timedelta(days=25)).isoformat():return None
    # Preserve the original corporate action refresh gate; also reconcile
    # adjusted-price changes in overlap that could imply an older correction.
    for x in incoming:
        before=known.get((x["price_date"],),{})
        if (x.get("dividends",0),x.get("split_factor",1))!=(before.get("dividends",0),before.get("split_factor",1)):return None
        if before and before.get("adjusted_close")!=x.get("adjusted_close"):
            return None
    changes=delta("yahoo_daily",incoming,old)
    hot=root["hot"]+[[root["next_ordinal"]+i,x] for i,x in enumerate(changes)]
    hot=[p for p in hot if start<=p[1]["price_date"]<cutoff]
    return dict(root,start=start,cutoff=cutoff,hot=hot,next_ordinal=root["next_ordinal"]+len(changes)),len(changes)

def market_audit(root,stock,sessions,sha):
    validate_root(root)
    first,last=sessions[0],sessions[-1];ss=set(sessions)
    cold={d:bool(v) for d,n,v in root["cold_dates"] if root["start"]<=d<root["cutoff"]}
    hot=latest_rows("yahoo_daily",[x for _,x in root["hot"]])
    raw=dict(cold);raw.update({k[0]:valid(v) for k,v in hot.items()})
    raw={d:v for d,v in raw.items() if first<=d<=last}
    observed=sorted(set(raw)&ss);good={d for d in observed if raw[d]}
    if observed and (observed[-1],) not in hot:return None # sparse case: exact full fallback
    close=hot[(observed[-1],)].get("close") if observed else None
    return describe(stock,observed,good,sessions,sha,close,len(set(raw)-ss),
        max(list(cold)+[k[0] for k in hot],default=None))

@lru_cache(maxsize=1)
def evidence_code():
    from .change_detection import code_identity
    return code_identity("market_archive.py","analytics.py","technical_valuation.py","market_health.py","incremental.py","auto_valuation.py","change_detection.py")

def evidence(root,sessions,sha):
    validate_root(root)
    hot=sorted(latest_rows("yahoo_daily",[x for _,x in root["hot"]]).values(),key=lambda x:x["price_date"])
    if not hot or (root["cold"] and len(hot)<HOT_DATES):return None
    # If cold observations overlap a recent session, compact technical levels
    # are not sufficient; use full reader instead.
    if root["cold"] and any(d>=sessions[-min(252,len(sessions))] for d,_,_ in root["cold_dates"] if d>=root["start"]):return None
    if hot[-1]["price_date"]>sessions[-1]:return None
    cold_months={x["price_date"][:7]:x for x in root["cold_months"] if x["price_date"]>=root["start"]}
    cold_months.update(monthly([r for _,r in root["hot"]]))
    # Positive monthly observations are used only for date-boundary checks
    # in the no-deep-research lane; append actual latest rows last.
    sample=[cold_months[k] for k in sorted(cold_months)]+hot[-2:]
    start=sessions[-min(252,len(sessions))];origin=date.fromisoformat(start);mask=0
    for x in hot:
        d=x["price_date"]
        if d>=start and valid(x):mask|=1<<(date.fromisoformat(d)-origin).days
    return dict(code=evidence_code(),hash=sha,session=sessions[-1],latest=hot[-1],
        coverage_start=start,good_days=format(mask,"x"),
        calendar_hash=sha256(canonical(sessions[-252:])).hexdigest(),
        technical=technical(hot),levels=assess_levels(hot,sessions),
        market_sample=sample)

def compatible(e,m,sessions):
    return bool(e and m and is_partitioned(m) and e.get("hash")==m["payload_sha256"]
        and e.get("code")==evidence_code() and e.get("session") and e["session"]<=sessions[-1]
        and e.get("coverage_start") and e["coverage_start"]<=sessions[-min(201,len(sessions))])

def compact_screen(e,m,sessions):
    if not compatible(e,m,sessions):return None
    try:
        origin=date.fromisoformat(e["coverage_start"]);mask=int(e["good_days"],16)
        if not isinstance(e.get("technical"),dict):return None
        return e["technical"],sum(not (mask>>(date.fromisoformat(d)-origin).days)&1 for d in sessions[-201:])
    except (ValueError,TypeError,KeyError):return None

def compact_levels(e,m,sessions):
    if not compatible(e,m,sessions):return None
    if e["session"]==sessions[-1] and e.get("calendar_hash")==sha256(canonical(sessions[-252:])).hexdigest() and isinstance(e.get("levels"),dict):
        return dict(e["levels"])
    if e.get("latest") and e["latest"]["price_date"]<sessions[-1]:
        return assess_levels([e["latest"]],sessions)
    return None
