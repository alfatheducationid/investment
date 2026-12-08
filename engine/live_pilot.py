"""Bounded real-source persistence verification. Does not mark universe complete."""
import json
from . import pipeline
from .supabase_state import SupabaseState
from .sources import listings,sec_tickers
from .universe import exname
from .analytics import fundamentals,technical
from .news import collect_news
def main():
    s=SupabaseState()
    day=pipeline.today()
    ls=listings();sec=sec_tickers()
    reports=[]
    for t in ("AAPL","JPM"):
        matches=[r for r in ls if r["ticker"]==t and r["asset_type"]=="unclassified"]
        sm=[x for x in sec if x["ticker"]==t and len(matches)==1 and exname(x["exchange"])==matches[0]["exchange"]]
        if len(matches)!=1 or len(sm)!=1:raise RuntimeError("live identity mismatch")
        cik=str(sm[0]["cik"]);d=pipeline.submissions(cik)
        if t not in d.get("tickers",[]) or str(d.get("sic")) in ("","6770","6722","6726"):raise RuntimeError("issuer identity mismatch")
        sid=pipeline.digest([t,matches[0]["exchange"],cik])[:24]
        r=dict(id=sid,ticker=t,company_name=matches[0]["company_name"],exchange=matches[0]["exchange"],cik=cik,sic=str(d["sic"]),status="ELIGIBLE",classification="common_equity",asset_type="stock",listing_status="active",currency="USD",metadata={"eligible_for_screening":True,"security_class":"common_equity"},pilot=True)
        existing=s.one("stocks",{"id":"eq."+sid})
        if not existing:s.upsert("stocks","id",[s.stock(r)])
        m=pipeline.market(s,r,day);f=pipeline.financial(s,r,day)
        mk="market/"+sid;fk="financial/"+sid
        m1=s.manifest(mk);f1=s.manifest(fk)
        fresh=SupabaseState()
        market=fresh.get(mk);fin=fresh.get(fk)
        if not market or not fin:raise RuntimeError("persistent readback failed")
        fresh.put(mk,market);fresh.put(fk,fin)
        if fresh.manifest(mk)["payload_sha256"]!=m1["payload_sha256"] or fresh.manifest(fk)["payload_sha256"]!=f1["payload_sha256"]:raise RuntimeError("identical replay changed manifest")
        if not fresh.get("filings/"+sid):raise RuntimeError("filing checkpoint missing")
        news={}
        try:news=collect_news(fresh,r,day)
        except (RuntimeError,ValueError,OSError) as e:news={"status":"UNAVAILABLE","reason":str(e)[:100]}
        report=dict(ticker=t,id=sid,market_count=len(market),financial_fact_count=len(fin),market=m,financial=f,news=news,technical_fields=len(technical(market)),annual_fundamental_fields=len(fundamentals(fin)),replay_same_manifest=True)
        reports.append(report)
        fresh.put("jobs/integration-pilot",{"attempted":[x["ticker"] for x in reports],"reports":reports,"full_universe_complete":False})
        if SupabaseState().get("jobs/integration-pilot")["attempted"]!=[x["ticker"] for x in reports]:raise RuntimeError("checkpoint resume failed")
        print(json.dumps(report),flush=True)
    print(json.dumps(dict(pilot_verified=True,tickers=len(reports),full_universe_complete=False,capacity=s.api.capacity())),flush=True)
if __name__=="__main__":main()
