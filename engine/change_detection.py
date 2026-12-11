"""Lightweight content identities; no new database tables or source writes."""
from pathlib import Path
from datetime import date,timedelta
from .pipeline import digest

def code_identity(*names):
    root=Path(__file__).parent
    return digest([(n,(root/n).read_text(encoding="utf-8")) for n in sorted(set(names))])

def manifest_map(s,ids):
    return {m["state_key"]:m for m in s.rows("raw_storage_manifest",{"select":"state_key,stock_id,object_path,payload_sha256,compressed_bytes,record_count"},order="state_key.asc") if m["stock_id"] in ids and m["state_key"].split("/",1)[0] in ("market","financial")}

def manifest_identity(manifests):
    return digest(sorted((k,m["payload_sha256"]) for k,m in manifests.items()))

def skip_result(stage,job,reason="UNCHANGED_INPUTS",**extra):
    return dict(status="UP_TO_DATE",stage=stage,reason=reason,cycle=job.get("cycle"),processed=0,pending=0,**extra)

def research_unchanged(job,pointer,fingerprint,day=None):
    if not pointer.get("cycle") or job.get("cycle")!=pointer["cycle"] or not fingerprint or job.get("input_fingerprint")!=fingerprint:
        return False
    if job.get("input_read_errors",0):return False
    if day is not None:
        boundary=job.get("next_time_recheck")
        if not boundary or day.isoformat()>=boundary:return False
        if day.isoformat()<job["cycle"]:return False
    return True

def next_time_recheck(day,market,facts,macro,config):
    # A date-only change can alter model admissibility even if source hashes
    # are identical. Recheck at month boundary and relevant age thresholds.
    candidates=[(day.replace(day=28)+timedelta(days=4)).replace(day=1)]
    def add(raw,offset=0):
        if not raw:return
        try:d=date.fromisoformat(str(raw)[:10])+timedelta(days=offset)
        except (ValueError,TypeError):return
        if d>day:candidates.append(d)
    for x in market:
        add(x.get("price_date"),8)
        add(x.get("price_date"),71)
        add(x.get("price_date"),1) # primary FCFF excludes day-of bar
    for x in facts:
        add(x.get("filed"));add(x.get("end"));add(x.get("end"),551)
    add(macro.get("as_of"));add(macro.get("as_of"),46)
    for k,age in (("share_bridge",365),("specialist_inputs",180)):
        x=config.get(k) or {}
        add(x.get("as_of"));add(x.get("as_of"),age+1)
    return min(candidates).isoformat()

def news_and_configs(s,ids,day):
    # Read only target names; consistent ordering and 90-day article window.
    ids=sorted(ids);news={sid:[] for sid in ids}
    for i in range(0,len(ids),100):
        group=ids[i:i+100]
        for r in s.rows("news",{"select":"stock_id,article_id,data","stock_id":"in.("+",".join(group)+")","published_at":"gte."+(day-timedelta(days=89)).isoformat()+"T00:00:00Z"},order="stock_id.asc,article_id.asc"):
            x=r["data"]
            if (day-timedelta(days=89)).isoformat()<=str(x.get("published",""))[:10]<=day.isoformat():news[r["stock_id"]].append(x)
    prefix="config/valuation_inputs/"
    configs={r["job_name"][len(prefix):]:r["checkpoint"] for r in s.rows("jobs",{"select":"job_name,checkpoint","job_name":"like."+prefix+"*"},order="job_name.asc") if r["job_name"].startswith(prefix) and r["job_name"][len(prefix):] in news}
    return news,configs
