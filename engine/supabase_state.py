"""Persistent State adapter for the twelve-table schema. No trade write paths.
Content-addressed rolling snapshots, verified before publishing the manifest."""
import argparse,gzip,hashlib,json,os
from collections import OrderedDict
from threading import Lock
from datetime import timedelta
from urllib.parse import quote,urlencode
from .object_storage import Storage,BUCKET
from .ingestion import canonical
from .incremental import latest_rows
from .analytics import fundamentals
from .normalization import normalize
from .financial import FACT_SCHEMA_VERSION
from . import pipeline

TABLES={"stocks","market_data","financials","news","screening","valuations","portfolio","watchlist","jobs","raw_storage_manifest"}
WRITE=TABLES-{"portfolio","watchlist"}
ARCHIVE_CACHE_BYTES=240_000_000
class SupabaseState:
    def __init__(self,stage="pilot",api=None):
        self.api=api or Storage()
        self.stage=stage
        self._archive_cache=OrderedDict()
        self._archive_cache_bytes=0
        self._archive_cache_lock=Lock()
        self.archive_egress_bytes=0
        self.archive_cache_hits=0
        # Candidate migration is explicitly opt-in. Existing v3 roots remain readable.
        self.partitioned_market_enabled=os.environ.get("PARTITIONED_MARKET_ENABLED")=="1"
        from .egress_budget import Meter
        self.api.egress_meter=Meter()
        self.api.capacity();self.api.bucket()
    def rest(self,table,params=None,method="GET",body=None):
        if table not in TABLES or (method!="GET" and table not in WRITE):raise ValueError("table outside engine scope")
        path="/rest/v1/"+table+("?"+urlencode(params) if params else "")
        h={"Content-Type":"application/json","Prefer":"resolution=merge-duplicates,return=representation,missing=default"}
        code,raw=self.api.call(path,method,canonical(body) if body is not None else None,h)
        if not 200<=code<300:raise RuntimeError(f"{table} {method} HTTP {code}")
        return json.loads(raw) if raw else []
    def rows(self,table,params=None,order=None):
        params=dict(params or {});out=[];offset=0
        if order:params["order"]=order
        while True:
            page=self.rest(table,dict(params,offset=offset,limit=200))
            out.extend(page)
            if len(page)<200:return out
            offset+=len(page)
    def one(self,table,params):
        found=self.rest(table,dict(params,limit=2))
        if len(found)>1:raise RuntimeError("nonunique state")
        return found[0] if found else None
    def upsert(self,table,conflict,rows):
        for i in range(0,len(rows),100):
            batch=rows[i:i+100]
            # Only identity columns are needed for the existing write-count gate.
            # Avoid echoing large market evidence or valuation rows.
            result=self.rest(table,{"on_conflict":conflict,"select":conflict},"POST",batch)
            if len(result)!=len(batch):raise RuntimeError(f"{table} write count mismatch")
    def job_projection(self,key,fields):
        select=",".join(k+":checkpoint->"+k for k in fields)
        return self.one("jobs",{"job_name":"eq."+key,"select":select}) or {}
    def eligible_stocks(self):
        j=self.job("universe-publish",{});cls=self.job_projection("universe-classification",["status","total","statuses"])
        if j.get("status")!="complete" or cls.get("status")!="VERIFIED" or cls.get("total")!=j.get("count"):
            return {r["id"]:r for r in self.get("universe",[]) if r["status"]=="ELIGIBLE"}
        rows=self.rows("stocks",{"select":"metadata","status":"eq.ELIGIBLE","metadata->>generation":"eq."+j["generation"]},order="id.asc")
        out={r["metadata"]["id"]:r["metadata"] for r in rows}
        if len(out)!=len(rows) or len(out)!=(cls.get("statuses") or {}).get("ELIGIBLE") or any(r.get("status")!="ELIGIBLE" for r in out.values()):
            raise RuntimeError("eligible universe coverage mismatch")
        return out
    def job(self,key,default=None):
        row=self.one("jobs",{"job_name":"eq."+key})
        return row["checkpoint"] if row else default
    def save_job(self,key,val):
        if os.environ.get("CHECKPOINT_RPC_ENABLED")=="1":
            code,raw=self.api.call("/rest/v1/rpc/investment_checkpoint_write","POST",canonical(dict(p_job_name=key,p_checkpoint=val)),{"Content-Type":"application/json"})
            if not 200<=code<300 or json.loads(raw) is not True:raise RuntimeError("checkpoint RPC verification failed")
            return
        # Returning the persisted checkpoint is already a write readback.
        # Retain exact equality check; avoid a second full GET.
        result=self.rest("jobs",{"on_conflict":"job_name","select":"job_name,checkpoint"},"POST",[dict(job_name=key,checkpoint=val)])
        if len(result)!=1 or result[0].get("job_name")!=key or result[0].get("checkpoint")!=val:
            raise RuntimeError("checkpoint readback mismatch")
    def stock(self,r):
        return dict(id=r["id"],ticker=r["ticker"],exchange=r.get("exchange") or "UNKNOWN",cik=r.get("cik"),company_name=r.get("company_name"),status=r["status"],asset_type=r.get("asset_type","stock"),currency=r.get("currency","USD"),metadata=r)
    def publish_universe(self,rows):
        if not rows:raise ValueError("empty universe")
        if len({x["id"] for x in rows})!=len(rows):raise ValueError("duplicate security identities")
        generation=pipeline.digest(rows)
        self.save_job("universe-publish",{"status":"publishing","generation":generation})
        self.upsert("stocks","id",[self.stock(dict(r,generation=generation)) for r in rows])
        found=self.rows("stocks",{"select":"id","metadata->>generation":"eq."+generation},order="id.asc")
        if {x["id"] for x in found}!={x["id"] for x in rows}:raise RuntimeError("universe readback mismatch")
        self.save_job("universe-publish",{"status":"complete","generation":generation,"count":len(rows)})
    def manifest(self,key):
        return self.one("raw_storage_manifest",{"state_key":"eq."+key})
    def _read_object(self,m,*,force_remote=False):
        identity=(m["object_path"],m["payload_sha256"],m["compressed_bytes"],m["record_count"])
        with self._archive_cache_lock:
            blob=None if force_remote else self._archive_cache.get(identity)
            if blob is not None:
                self._archive_cache.move_to_end(identity)
                self.archive_cache_hits+=1
        downloaded=blob is None
        if downloaded:
            path=quote(BUCKET+"/"+m["object_path"],safe="/")
            code,blob=self.api.call("/storage/v1/object/authenticated/"+path)
            with self._archive_cache_lock:self.archive_egress_bytes+=len(blob)
            if code!=200:raise RuntimeError("private object unavailable")
        raw=gzip.decompress(blob)
        if len(blob)!=m["compressed_bytes"] or hashlib.sha256(raw).hexdigest()!=m["payload_sha256"]:raise RuntimeError("object hash mismatch")
        rows=json.loads(raw)
        if isinstance(rows,list) and len(rows)!=m["record_count"]:raise RuntimeError("object row count mismatch")
        # Store only verified compressed bytes; each caller receives a new
        # decoded object, so mutation cannot poison later readers.
        if downloaded and len(blob)<=ARCHIVE_CACHE_BYTES:
            with self._archive_cache_lock:
                if identity not in self._archive_cache:
                    self._archive_cache[identity]=blob
                    self._archive_cache_bytes+=len(blob)
                while self._archive_cache_bytes>ARCHIVE_CACHE_BYTES:
                    _,removed=self._archive_cache.popitem(last=False)
                    self._archive_cache_bytes-=len(removed)
        return rows
    def download(self,m,*,force_remote=False):
        from .market_archive import is_partitioned,validate_root,reconstruct
        data=self._read_object(m,force_remote=force_remote)
        if is_partitioned(m):
            return reconstruct(validate_root(data,m),lambda desc:self._read_object(desc,force_remote=force_remote))
        if not isinstance(data,list):raise RuntimeError("invalid archive object type")
        return data
    def market_audit(self,m,stock,sessions):
        from .market_archive import is_partitioned,validate_root,market_audit
        if not is_partitioned(m):return None
        return market_audit(validate_root(self._read_object(m),m),stock,sessions,m["payload_sha256"])
    def market_evidence_map(self,manifests):
        from .market_archive import is_partitioned
        ids={m["stock_id"] for m in manifests.values() if is_partitioned(m)}
        if not ids:return {}
        out={}
        # Select only the compact proof, not the entire raw snapshot.
        fields=["code","hash","session","coverage_start"]
        fields+=["good_days","technical"] if self.stage=="screen" else ["latest","calendar_hash","levels","market_sample"]
        select="stock_id,"+",".join(k+":data->market_evidence->"+(">" if k in ("code","hash","session","coverage_start","good_days","calendar_hash") else "")+k for k in fields)
        for r in self.rows("market_data",{"select":select},order="stock_id.asc"):
            if r["stock_id"] in ids and r.get("hash"):out[r["stock_id"]]={k:r.get(k) for k in fields}
        return out
    def financial_evidence_map(self,manifests):
        ids={m["stock_id"] for k,m in manifests.items() if k.startswith("financial/")}
        if not ids:return {}
        return {r["stock_id"]:r["proof"] for r in self.rows("financials",{"select":"stock_id,proof:data->health->valuation_context_proof"},order="stock_id.asc")
                if r["stock_id"] in ids and r.get("proof")}
    def _write_partition_object(self,value,path,count):
        from .market_archive import pack
        m,blob=pack(value,path,count)
        self.api.capacity(len(blob))
        target=quote(BUCKET+"/"+m["object_path"],safe="/")
        code,_=self.api.call("/storage/v1/object/"+target,"POST",blob,{"Content-Type":"application/gzip","x-upsert":"false"})
        if code not in (200,201,400,409):raise RuntimeError("partition upload failed")
        if self._read_object(m,force_remote=True)!=value:raise RuntimeError("partition readback mismatch")
        return m
    def _remove_partition_object(self,path):
        code,_=self.api.call("/storage/v1/object/"+quote(BUCKET+"/"+path,safe="/"),"DELETE")
        if code not in (200,204,404):raise RuntimeError("superseded partition cleanup failed")
    def collect_partitioned_market(self,stock,day,pull,*,force_full=False,expected_session=None,sessions=None):
        from .market_archive import is_partitioned,validate_root,build,incremental,root_count,evidence,pack
        from .incremental import active_rows,delta
        sid=stock["id"];key="market/"+sid;old=self.manifest(key)
        if not self.partitioned_market_enabled and not is_partitioned(old):return None
        root_old=validate_root(self._read_object(old),old) if is_partitioned(old) else None
        path="v3/"+key
        candidate=None
        if root_old and not force_full:
            incoming=pull(False)
            candidate=incremental(root_old,incoming,day)
        if candidate is not None:
            root,new=candidate
        else:
            old_rows=self.download(old) if old else []
            incoming=pull(True)
            changes=delta("yahoo_daily",incoming,old_rows)
            root=build(active_rows("yahoo_daily",old_rows+changes,day),day,
                lambda rows:self._write_partition_object(rows,path+"/cold",len(rows)))
            new=len(changes)
        validate_root(root)
        m,_=pack(root,path+"/root",root_count(root))
        if not old or old["payload_sha256"]!=m["payload_sha256"]:
            m=self._write_partition_object(root,path+"/root",root_count(root))
            m.update(state_key=key,stock_id=sid)
            self.upsert("raw_storage_manifest","state_key",[m])
            actual=self.manifest(key)
            if not actual or any(actual[k]!=v for k,v in m.items()):raise RuntimeError("partition manifest readback mismatch")
            if old and old["object_path"]!=m["object_path"]:self._remove_partition_object(old["object_path"])
            if root_old and root_old["cold"] and root_old["cold"]!=root["cold"]:
                self._remove_partition_object(root_old["cold"]["object_path"])
        recent=latest_rows("yahoo_daily",[x for _,x in root["hot"]])
        if recent:
            latest=max(recent.values(),key=lambda x:x["price_date"])
            proof=evidence(root,sessions,m["payload_sha256"]) if sessions else None
            snapshot=dict(latest)
            if proof is not None:snapshot["market_evidence"]=proof
            self.upsert("market_data","stock_id",[dict(stock_id=sid,price_date=latest["price_date"],close=latest["close"],data=snapshot)])
        return dict(new=new,last=incoming[-1]["price_date"],expected_session=expected_session)
    def archive(self,key,rows):
        sid=key.split("/",1)[1];old=self.manifest(key)
        from .market_archive import is_partitioned
        if is_partitioned(old):raise RuntimeError("partitioned archive requires partitioned collector")
        raw=canonical(rows);sha=hashlib.sha256(raw).hexdigest()
        blob=gzip.compress(raw,mtime=0)
        if old and old["payload_sha256"]==sha:
            if self.download(old)!=rows:raise RuntimeError("snapshot replay mismatch")
            return
        path=f"v2/{key}/{sha}.json.gz";target=quote(BUCKET+"/"+path,safe="/")
        self.api.capacity(len(blob))
        code,_=self.api.call("/storage/v1/object/"+target,"POST",blob,{"Content-Type":"application/gzip","x-upsert":"false"})
        if code not in (200,201,400,409):raise RuntimeError("storage upload failed")
        m=dict(state_key=key,stock_id=sid,object_path=path,payload_sha256=sha,compressed_bytes=len(blob),record_count=len(rows))
        if self.download(m,force_remote=True)!=rows:raise RuntimeError("object roundtrip mismatch")
        self.upsert("raw_storage_manifest","state_key",[m])
        actual=self.manifest(key)
        if not actual or any(actual[k]!=v for k,v in m.items()):raise RuntimeError("manifest readback mismatch")
        # All in-window versions are in the new verified snapshot. Remove only
        # the superseded physical copy, not facts retained in the logical archive.
        if old and old["object_path"]!=path:
            code,_=self.api.call("/storage/v1/object/"+quote(BUCKET+"/"+old["object_path"],safe="/"),"DELETE")
            if code not in (200,204,404):raise RuntimeError("old object cleanup failed; new snapshot remains verified")
    def save_financial_health(self,sid,health,metrics=None):
        row=self.one("financials",{"stock_id":"eq."+sid})
        return self.save_financial_health_from_row(sid,row,health,metrics)
    def save_financial_health_from_row(self,sid,row,health,metrics=None):
        if not row:raise RuntimeError("financial snapshot missing")
        data=dict(row["data"],health=health)
        if metrics is not None:data["annual_metrics"]=metrics
        self.upsert("financials","stock_id",[dict(stock_id=sid,period_end=row["period_end"],filing_ids=row["filing_ids"],data=data)])
    def financial_schema_version(self,sid):
        row=self.one('financials',{'stock_id':'eq.'+sid,'select':'data'})
        return (row or {}).get('data',{}).get('fact_schema_version')
    def get(self,key,default=None):
        if key=="universe":
            j=self.job("universe-publish",{})
            if not j:return default
            if j.get("status")!="complete":
                if self.stage!="universe":raise RuntimeError("universe publication incomplete")
                rows=self.rows("stocks",{"select":"metadata"},order="id.asc")
            else:
                rows=self.rows("stocks",{"select":"metadata","metadata->>generation":"eq."+j["generation"]},order="id.asc")
                if len(rows)!=j["count"]:raise RuntimeError("universe coverage mismatch")
            return [x["metadata"] for x in rows]
        if key.startswith(("market/","financial/")):
            m=self.manifest(key)
            return self.download(m) if m else default
        if key.startswith("filings/"):
            row=self.one("financials",{"stock_id":"eq."+key.split("/",1)[1]})
            return row["filing_ids"] if row else default
        if key.startswith("news/"):
            rows=self.rows("news",{"stock_id":"eq."+key.split("/",1)[1],"select":"data"},order="article_id.asc")
            return [r["data"] for r in rows]
        if key.startswith(("screening/","valuations/")):
            table,cycle=key.split("/",1)
            if cycle=="latest":
                j=self.job(table+"-latest",{})
                if not j:return default
                cycle=j["cycle"]
            rows=self.rows(table,{"cycle":"eq."+cycle,"select":"data"},order="stock_id.asc")
            return [r["data"] for r in rows]
        if key=="holdings":
            return sorted({r["stock_id"] for r in self.rows("portfolio",{"select":"stock_id","stock_id":"not.is.null"},order="id.asc")})
        if key=="watchlist":
            return [r["stock_id"] for r in self.rows("watchlist",{"select":"stock_id"},order="stock_id.asc")]
        if key=="portfolio_securities":
            ids=set(self.get("holdings",[]))|set(self.get("watchlist",[]))
            if not ids:return []
            out=[]
            ids=sorted(ids)
            for i in range(0,len(ids),100):
                out.extend(x["metadata"] for x in self.rows("stocks",{"select":"metadata","id":"in.("+",".join(ids[i:i+100])+")"},order="id.asc"))
            return out
        if key.startswith("jobs/"):return self.job(key[5:],default)
        if key=="approved_technical_curves" or key.startswith("valuation_inputs/"):return self.job("config/"+key,default)
        raise ValueError("unmapped state key")
    def put(self,key,val):
        if key=="universe":return self.publish_universe(val)
        if key.startswith("jobs/"):return self.save_job(key[5:],val)
        if key.startswith(("market/","financial/")):
            kind,sid=key.split("/",1)
            self.archive(key,val)
            if kind=="market":
                rows=latest_rows("yahoo_daily",val)
                if rows:
                    x=max(rows.values(),key=lambda r:r["price_date"])
                    self.upsert("market_data","stock_id",[dict(stock_id=sid,price_date=x["price_date"],close=x["close"],data=x)])
            else:
                old=self.one("financials",{"stock_id":"eq."+sid}) or {}
                self.upsert("financials","stock_id",[dict(stock_id=sid,period_end=max((x["end"] for x in val),default=None),filing_ids=old.get("filing_ids",[]),data={"fact_schema_version":FACT_SCHEMA_VERSION,"fact_count":len(val),"annual_metrics":fundamentals(val),"normalized_latest":{k:{typ:seq[-1] for typ,seq in v.items() if seq} for k,v in normalize(val).items()}})])
            return
        if key.startswith("filings/"):
            sid=key.split("/",1)[1]
            row=self.one("financials",{"stock_id":"eq."+sid})
            if not row:raise RuntimeError("persist facts before filing checkpoint")
            self.upsert("financials","stock_id",[dict(stock_id=sid,period_end=row["period_end"],data=row["data"],filing_ids=val)])
            return
        if key.startswith("news/"):
            sid=key.split("/",1)[1]
            self.upsert("news","stock_id,article_id",[dict(stock_id=sid,article_id=x["id"],published_at=x["published"],url=x["url"],data=x) for x in val])
            return
        if key.startswith(("screening/","valuations/")):
            table,cycle=key.split("/",1)
            if cycle=="latest":
                # The caller already wrote a dated cycle. Do not write duplicates.
                if not hasattr(self,"_published") or table not in self._published:raise RuntimeError("no complete dated cycle")
                day,count=self._published[table]
                if count!=len(val):raise RuntimeError("latest count mismatch")
                return self.save_job(table+"-latest",dict(cycle=day,count=count))
            rows=[]
            for x in val:
                row=dict(stock_id=x["stock_id"],cycle=cycle,status=x["status"],data=x)
                if table=="screening":row.update(core_score=x.get("core"),tactical_score=x.get("tactical"))
                else:row["intrinsic_value"]=x.get("intrinsic_value")
                rows.append(row)
            self.upsert(table,"stock_id,cycle",rows)
            found=self.rows(table,{"cycle":"eq."+cycle,"select":"stock_id"},order="stock_id.asc")
            if {x["stock_id"] for x in found}!={x["stock_id"] for x in rows}:raise RuntimeError("cycle readback mismatch")
            if not hasattr(self,"_published"):self._published={}
            self._published[table]=(cycle,len(rows));return
        raise ValueError("state key outside write scope")
    def news_ids(self,sid,day):
        return [r["article_id"] for r in self.rows("news",{"stock_id":"eq."+sid,"select":"article_id","published_at":"gte."+(day-timedelta(days=89)).isoformat()+"T00:00:00Z"},order="article_id.asc")]
    def expire_news(self,day):
        self.rest("news",{"published_at":"lt."+(day-timedelta(days=89)).isoformat()+"T00:00:00Z"},"DELETE")
def main():
    p=argparse.ArgumentParser();p.add_argument("stage",choices=["universe","collect-market","collect-financial","collect-news","screen","analyze"]);a=p.parse_args()
    s=SupabaseState(a.stage);day=pipeline.today()
    if a.stage=="universe":result=pipeline.universe(s)
    elif a.stage=="collect-market":result=pipeline.run_collection(s,a.stage,day,pipeline.market)
    elif a.stage=="collect-financial":result=pipeline.run_collection(s,a.stage,day,pipeline.financial)
    elif a.stage=="collect-news":
        s.expire_news(day);result=pipeline.run_collection(s,a.stage,day,pipeline.collect_news)
    elif a.stage=="screen":result=pipeline.screen(s,day)
    else:result=pipeline.analyze(s,day)
    print(json.dumps(result,sort_keys=True))
if __name__=="__main__":main()
