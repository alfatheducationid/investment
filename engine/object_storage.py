"""Private content-addressed raw storage pilot. No mutation of legacy rows."""
import argparse,base64,gzip,hashlib,json,os,re,time
from collections import defaultdict
from urllib.parse import urlencode,quote
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from .ingestion import Store,collect,canonical,URL

BUCKET="investment-raw-private"
DB_LIMIT=450_000_000
STORAGE_LIMIT=800_000_000
class Storage(Store):
    def call(self,path,method="GET",data=None,headers=None):
        h=dict(self.headers);h.update(headers or {})
        if path.startswith("/rest/v1/"):h.setdefault("Accept-Encoding","gzip")
        # Read requests are safe to repeat; capacity RPC is read-only despite POST.
        # Never blindly replay a storage mutation or unknown POST.
        safe=method=="GET" or (method=="POST" and path=="/rest/v1/rpc/ingestion_capacity_read")
        attempts=4 if safe else 1
        for i in range(attempts):
            meter=getattr(self,"egress_meter",None)
            if meter:meter.permit()
            try:
                with urlopen(Request(URL+path,data=data,headers=h,method=method),timeout=60) as r:
                    raw=r.read()
                    if meter:meter.observe(len(raw),r.headers.get("CF-Cache-Status","") if r.headers else "")
                    if r.headers and str(r.headers.get("Content-Encoding","")).lower()=="gzip":raw=gzip.decompress(raw)
                    return r.status,raw
            except HTTPError as e:
                code=e.code
                raw=e.read()
                if meter:meter.observe(len(raw),e.headers.get("CF-Cache-Status","") if e.headers else "")
                if e.headers and str(e.headers.get("Content-Encoding","")).lower()=="gzip":raw=gzip.decompress(raw)
                if code not in (408,429,500,502,503,504) or i+1==attempts:return code,raw
                after=e.headers.get("Retry-After","") if e.headers else ""
                delay=min(120,max(2**(i+1),int(after))) if after.isdigit() else 2**(i+1)
            except (URLError,TimeoutError,ConnectionError):
                if i+1==attempts:raise RuntimeError("Supabase transport failure") from None
                delay=2**(i+1)
            time.sleep(delay)
    def rest(self,path,method="GET",body=None):
        code,raw=self.call("/rest/v1/"+path,method,canonical(body) if body is not None else None,{"Content-Type":"application/json","Prefer":"resolution=ignore-duplicates,return=representation"})
        if not 200<=code<300:raise RuntimeError("REST HTTP "+str(code))
        return json.loads(raw)
    def bucket(self):
        path="/storage/v1/bucket/"+BUCKET
        status,raw=self.call(path)
        if status in (400,404):
            status,_=self.call("/storage/v1/bucket","POST",canonical(dict(id=BUCKET,name=BUCKET,public=False)),{"Content-Type":"application/json"})
            if status not in (200,201,400,409):raise RuntimeError("bucket creation HTTP "+str(status))
            status,raw=self.call(path)
        if status!=200 or json.loads(raw).get("public") is not False:raise RuntimeError("private bucket verification failed")
    def capacity(self,extra=0):
        c=self.rest("rpc/ingestion_capacity_read","POST",{})
        if c["unknown_sizes"] or c["db_bytes"]>=DB_LIMIT or c["storage_bytes"]+extra>STORAGE_LIMIT:
            raise RuntimeError("capacity guard blocked write")
        return c

def consolidate(stock_id,batches):
    grouped=defaultdict(list)
    for b in batches:
        grouped[b["source_kind"]].append(b)
    for kind,parts in sorted(grouped.items()):
        rows=[]
        for b in parts:
            rows.extend(json.loads(gzip.decompress(base64.b64decode(b["payload"]))))
        raw=canonical(sorted(rows,key=canonical))
        digest=hashlib.sha256(raw).hexdigest()
        blob=gzip.compress(raw,mtime=0)
        path=f"{stock_id}/{kind}/{digest}.json.gz"
        manifest=dict(stock_id=stock_id,source_kind=kind,payload_sha256=digest,object_path=path,compressed_bytes=len(blob),record_count=len(rows),first_date=min(b["first_date"] for b in parts),last_date=max(b["last_date"] for b in parts),source_url=parts[0]["source_url"])
        yield manifest,blob

def persist(store,manifest,blob):
    path=quote(BUCKET+"/"+manifest["object_path"],safe="/")
    download="/storage/v1/object/authenticated/"+path
    status,raw=store.call(download)
    uploaded=0
    if status in (400,404):
        store.capacity(len(blob))
        status,_=store.call("/storage/v1/object/"+path,"POST",blob,{"Content-Type":"application/gzip","x-upsert":"false"})
        if status in (200,201):uploaded=1
        elif status not in (400,409):raise RuntimeError("upload HTTP "+str(status))
        status,raw=store.call(download)
    if status!=200:raise RuntimeError("download HTTP "+str(status))
    unpacked=gzip.decompress(raw)
    if hashlib.sha256(unpacked).hexdigest()!=manifest["payload_sha256"] or len(json.loads(unpacked))!=manifest["record_count"] or len(raw)!=manifest["compressed_bytes"]:
        raise RuntimeError("object read-back integrity failed")
    inserted=store.rest("raw_storage_manifest?"+urlencode(dict(on_conflict="stock_id,source_kind,payload_sha256",select="object_path")),"POST",[manifest])
    found=store.rest("raw_storage_manifest?"+urlencode(dict(object_path="eq."+manifest["object_path"],select="payload_sha256,compressed_bytes,record_count")))
    if len(found)!=1 or any(found[0][k]!=manifest[k] for k in ("payload_sha256","compressed_bytes","record_count")):raise RuntimeError("manifest integrity failed")
    return uploaded,len(inserted)

def main():
    p=argparse.ArgumentParser();p.add_argument("--ticker",required=True);a=p.parse_args()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,14}",a.ticker):p.error("invalid ticker")
    store=Storage()
    batches,_=collect(a.ticker,store)
    objects=list(consolidate(batches[0]["stock_id"],batches))
    before=store.capacity(sum(len(b) for _,b in objects))
    store.bucket()
    first=[persist(store,m,b) for m,b in objects]
    replay=[persist(store,m,b) for m,b in objects]
    if any(x!=(0,0) for x in replay):raise RuntimeError("replay inserted data")
    print(json.dumps(dict(ticker=a.ticker,objects=[{k:m[k] for k in ("source_kind","record_count","compressed_bytes","first_date","last_date")} for m,_ in objects],first=first,replay=replay,before=before,after=store.capacity(),verified=True)))
if __name__=="__main__":main()
