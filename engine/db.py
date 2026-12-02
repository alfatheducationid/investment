"""Read-only Supabase REST adapter; no write endpoints."""
import json,os,time
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError

class DB:
    def __init__(self):
        self.url=os.environ["SUPABASE_URL"].rstrip("/")
        u=urlsplit(self.url)
        if u.scheme!="https" or not u.hostname or not u.hostname.endswith(".supabase.co") or u.path or u.query or u.fragment or u.username or u.password:
            raise ValueError("expected HTTPS Supabase project URL")
        key=os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        if not key:
            raise ValueError("missing server-side credential")
        self.headers={"apikey":key,"Accept":"application/json"}
        if not key.startswith("sb_secret_"):
            self.headers["Authorization"]="Bearer "+key

    def screening(self,cycle,limit=None,page_size=100):
        last=0
        remaining=limit
        while remaining is None or remaining>0:
            take=page_size if remaining is None else min(page_size,remaining)
            params=dict(select="id,stock_id,status,fundamental_metrics,technical_metrics,core_score",cycle_id=f"eq.{cycle}",id=f"gt.{last}",order="id.asc",limit=take)
            req=Request(self.url+"/rest/v1/screening?"+urlencode(params),headers=self.headers)
            for attempt in range(4):
                try:
                    with urlopen(req,timeout=45) as response:
                        rows=json.load(response)
                    break
                except HTTPError as exc:
                    if exc.code not in (429,500,502,503,504) or attempt==3:
                        raise RuntimeError(f"Supabase HTTP {exc.code}") from None
                except (URLError,TimeoutError):
                    if attempt==3:
                        raise RuntimeError("Supabase connection failed") from None
                time.sleep(2**attempt)
            if not rows:
                break
            yield from rows
            last=rows[-1]["id"]
            if remaining is not None:
                remaining-=len(rows)
