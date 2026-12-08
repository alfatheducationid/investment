"""Offline stage integration fixture. Never used by production collectors."""
import argparse,json,tempfile
from datetime import date,timedelta,datetime,timezone
from unittest.mock import patch
from . import pipeline
from .analytics import screen,analyze

DAY=date(2026,12,8)
def seed(s):
    stocks=[dict(id=str(i),ticker="FIX"+str(i),status="ELIGIBLE",sic="3571",cik=str(i),listing_status="active",currency="USD") for i in range(1,13)]
    s.put("universe",stocks)
    return stocks
def bars(i):
    return [dict(price_date=(DAY-timedelta(days=300-j)).isoformat(),open=20+i+j*.1,high=21+i+j*.1,low=19+i+j*.1,close=20+i+j*.1,adjusted_close=20+i+j*.1,volume=1000+j,dividends=0,split_factor=1,source="fixture") for j in range(300)]
def facts(i):
    rows=[]
    for y in (2024,2025):
        end=f"{y}-12-31";start=f"{y}-01-01"
        for tag,v in (("Revenues",1000+i*(y-2023)),("NetIncomeLoss",100+i*(y-2023)),("OperatingIncomeLoss",130+i),("StockholdersEquity",500+i),("LongTermDebt",100),("ShortTermBorrowings",20),("NetCashProvidedByUsedInOperatingActivities",150+i),("PaymentsToAcquirePropertyPlantAndEquipment",50)):
            rows.append(dict(taxonomy="us-gaap",tag=tag,unit="USD",value=v,start=None if tag in ("StockholdersEquity","LongTermDebt","ShortTermBorrowings") else start,end=end,filed=f"{y+1}-02-01",form="10-K",accession=f"fixture-{y}",fy=y,fp="FY",frame=None,source="fixture"))
    return rows
def source_chart(symbol):
    rows=bars(1)
    timestamps=[int(datetime.fromisoformat(r["price_date"]+"T15:00:00+00:00").timestamp()) for r in rows]
    return {"chart":{"error":None,"result":[{"meta":{"symbol":symbol,"exchangeTimezoneName":"America/New_York","currency":"USD"},"timestamp":timestamps,"indicators":{"quote":[{k:[r[k] for r in rows] for k in ("open","high","low","close","volume")}],"adjclose":[{"adjclose":[r["adjusted_close"] for r in rows]}]}}]}}
def source_facts(cik):
    by={}
    for x in facts(int(cik)):
        q=by.setdefault(x["tag"],{"units":{"USD":[]}})["units"]["USD"]
        f=dict(end=x["end"],filed=x["filed"],val=x["value"],form=x["form"],accn=x["accession"],fy=x["fy"],fp=x["fp"])
        if x["start"]:f["start"]=x["start"]
        q.append(f)
    return {"cik":int(cik),"facts":{"us-gaap":by}},"fixture"
def finish_screen(s,stocks):
    for r in stocks:
        i=int(r["id"]);s.put("market/"+r["id"],bars(i));s.put("financial/"+r["id"],facts(i))
    for k in ("collect-market","collect-financial"):s.put("jobs/"+k,{"initial_complete":True})
    # Synthetic test curves ONLY, not approved operating parameters.
    s.put("approved_technical_curves",{"rsi14":[[0,0],[60,100],[100,10]],"relative_volume":[[0,0],[1.5,100],[5,0]],"atr14_pct":[[0,0],[.03,100],[.2,0]]})
    result=screen(s,DAY)
    assert result["attempted"]==12 and result["ranked"]==12,result
    return result
def run(stage):
    with tempfile.TemporaryDirectory() as d:
        s=pipeline.State(d)
        if stage=="universe":
            # Exercise the full decision flow with one operating equity and ETF.
            listing=[dict(ticker="FIX",company_name="Fixture Corp - Common Stock",exchange="NASDAQ",etf_flag="N",source="fixture"),dict(ticker="FETF",company_name="Fixture ETF",exchange="NASDAQ",etf_flag="Y",source="fixture")]
            def directory_mock(text,flag):return (listing if flag else [],"fixture",0)
            with patch.object(pipeline,"directory",side_effect=directory_mock),patch.object(pipeline,"fetch",return_value="fixture"),patch.object(pipeline,"sec_tickers",return_value=[dict(ticker="FIX",exchange="Nasdaq",cik=1,name="Fixture Corp")]),patch.object(pipeline,"submissions",return_value={"cik":1,"sic":"3571","tickers":["FIX"],"filings":{"recent":{"form":["10-K"]}}}):
                result=pipeline.universe(s)
            assert result["statuses"]=={"EXCLUDED":1,"ELIGIBLE":1},result
            return result
        stocks=seed(s)
        if stage=="collect-market":
            with patch.object(pipeline,"yahoo_chart",side_effect=lambda symbol,years:(source_chart(symbol),"fixture")):
                result=pipeline.run_collection(s,stage,DAY,pipeline.market)
            assert result["results"]=={"OK":12},result
            return result
        if stage=="collect-financial":
            sub={"filings":{"recent":{"accessionNumber":["fixture-2024","fixture-2025"],"form":["10-K","10-K"]}}}
            with patch.object(pipeline,"submissions",return_value=sub),patch.object(pipeline,"sec_facts",side_effect=source_facts) as pull:
                result=pipeline.run_collection(s,stage,DAY,pipeline.financial)
                assert result["results"]=={"OK":12},result
                assert pull.call_count==12
                result=pipeline.run_collection(s,stage,DAY+timedelta(days=1),pipeline.financial)
                assert result["results"]=={"OK":12} and pull.call_count==12,result
            return result
        if stage=="collect-news":
            xml='<rss><channel><item><title>Fixture news</title><link>https://example.com/fixture</link><pubDate>Tue, 08 Dec 2026 00:00:00 GMT</pubDate></item></channel></rss>'
            with patch("engine.news.fetch",return_value=xml):
                result=pipeline.run_collection(s,stage,DAY,pipeline.collect_news)
                assert result["results"]=={"OK":12},result
                result=pipeline.run_collection(s,stage,DAY+timedelta(days=1),pipeline.collect_news)
            assert len(s.get("news/1"))==1,result
            return result
        result=finish_screen(s,stocks)
        if stage=="screen":return result
        model={"method":"FCFE","sources":["synthetic fixture"],"share_basis":"synthetic common shares","scenarios":{k:{"cashflows":[v]*5,"discount_rate":.1,"terminal_growth":.02,"shares":10} for k,v in (("bear",5),("base",10),("bull",15))}}
        s.put("valuation_inputs/1",model)
        result=analyze(s,DAY)
        assert result["attempted"]==12 and result["status"]=={"PROVISIONAL":1,"BLOCKED":11},result
        return result
def main():
    p=argparse.ArgumentParser()
    p.add_argument("stage",choices=["universe","collect-market","collect-financial","collect-news","screen","analyze"])
    a=p.parse_args()
    print(json.dumps({"fixture":True,"stage":a.stage,"result":run(a.stage)},sort_keys=True))
if __name__=="__main__":main()
