"""Read-only full-universe automatic model assessment, not official ANALYZE."""
import json
from collections import Counter
from . import pipeline
from .analytics import profile,value_model
from .auto_valuation import build,MACRO
from .valuation import margin_of_safety
from .supabase_state import SupabaseState
from .sources import yahoo_chart
from .market import normalize_chart
def main():
    s=SupabaseState("valuation-diagnostic");day=pipeline.today()
    stocks=pipeline.eligible(s)
    issuer=Counter(x.get("cik") for x in stocks.values() if x.get("cik"))
    manifests=s.rows("raw_storage_manifest",{"select":"state_key,stock_id,object_path,payload_sha256,compressed_bytes,record_count"},order="state_key.asc")
    m={x["state_key"]:x for x in manifests}
    raw,url=yahoo_chart("SPY",5);bench=normalize_chart(raw,"SPY",url)["rows"]
    counts=Counter();reasons=Counter();methods=Counter();examples={}
    for i,(sid,r) in enumerate(stocks.items(),1):
        try:
            fk,mk="financial/"+sid,"market/"+sid
            if fk not in m or mk not in m:raise ValueError("missing financial or market history")
            if profile(r) in ("reit","crypto","brokerage"):raise ValueError("specialist model inputs require issuer evidence: "+str(profile(r)))
            f=s.download(m[fk]);bars=s.download(m[mk])
            model=build(r,profile(r),f,bars,bench,day,issuer_listings=issuer[r.get("cik")])
            values=value_model(model)
            counts["PROVISIONAL"]+=1;methods[model["method"]]+=1
            # Small example per method for review, not a top-N assessment limit.
            examples.setdefault(model["method"],dict(ticker=r["ticker"],price=model["price"],period_end=model["period_end"],scenarios=values,mos=margin_of_safety(values["base"],model["price"]),assumptions=model["assumption_basis"]))
        except (ValueError,KeyError,TypeError,ZeroDivisionError,RuntimeError,OSError) as e:
            counts["UNRESOLVED"]+=1;reasons[str(e)[:160]]+=1
        if i%1000==0:print(json.dumps(dict(stage="progress",assessed=i,status=dict(counts))),flush=True)
    print(json.dumps(dict(status="RESEARCH_ONLY",assessed=len(stocks),counts=dict(counts),methods=dict(methods),unresolved_reasons=dict(reasons),examples=examples,macro=MACRO,official_valuations_published=0),sort_keys=True),flush=True)
if __name__=="__main__":main()
