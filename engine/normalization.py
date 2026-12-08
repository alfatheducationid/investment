"""Period-safe USD XBRL normalization with source lineage; no fabricated TTM."""
from datetime import date,timedelta
from collections import defaultdict
from math import isfinite
CONCEPTS={
"revenue":("RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet","Revenue"),
"net_income":("NetIncomeLoss","ProfitLoss"),
"operating_income":("OperatingIncomeLoss","ProfitLossFromOperatingActivities"),
"cash_from_operations":("NetCashProvidedByUsedInOperatingActivities","CashFlowsFromUsedInOperatingActivities"),
"capex":("PaymentsToAcquirePropertyPlantAndEquipment","PurchaseOfPropertyPlantAndEquipment"),
"equity":("StockholdersEquity","Equity"),
"cash":("CashAndCashEquivalentsAtCarryingValue","CashAndCashEquivalents"),
"assets":("Assets",),
"liabilities":("Liabilities",),
"long_debt":("LongTermDebt","LongTermDebtNoncurrent"),
"short_debt":("ShortTermBorrowings",),
"diluted_shares":("WeightedAverageNumberOfDilutedSharesOutstanding","DilutedWeightedAverageShares"),
}
BALANCE={"equity","cash","assets","liabilities","long_debt","short_debt"}
def duration(x):return (date.fromisoformat(x["end"])-date.fromisoformat(x["start"])).days+1
def pick(facts,tags,unit,instant=False):
    # Select a consistent taxonomy/concept/unit; do not stitch alternate concepts.
    groups=defaultdict(list)
    for x in facts:
        if x.get("tag") not in tags or x.get("unit")!=unit or bool(x.get("start"))==instant:continue
        if not isinstance(x.get("value"),(float,int)) or not isfinite(x["value"]):continue
        groups[(x.get("taxonomy"),x["tag"])].append(x)
    if not groups:return []
    def quality(g):
        k,rows=g;return (len({(x.get("start"),x["end"]) for x in rows}),-tags.index(k[1]),str(k[0]))
    _,rows=max(groups.items(),key=quality)
    latest={}
    for x in rows:
        k=(x.get("start"),x["end"]);old=latest.get(k)
        if old is None or x["filed"]>old["filed"]:latest[k]=x
        elif x["filed"]==old["filed"] and x["value"]!=old["value"]:
            latest[k]=dict(x,value=None,ambiguous=True)
    return sorted((x for x in latest.values() if x["value"] is not None),key=lambda x:(x["end"],x.get("start") or ""))
def entry(x):
    return dict(start=x.get("start"),end=x["end"],value=x["value"],unit=x["unit"],tag=x["tag"],taxonomy=x.get("taxonomy"),accession=x.get("accession"),filed=x["filed"],source=x.get("source"),basis="reported")
def contiguous(a,b):
    return date.fromisoformat(b["start"])==date.fromisoformat(a["end"])+timedelta(days=1)
def normalize(facts):
    out={}
    for name,tags in CONCEPTS.items():
        rows=pick(facts,tags,"shares" if name=="diluted_shares" else "USD",name in BALANCE)
        if name in BALANCE:
            out[name]={"instant":[entry(x) for x in rows]};continue
        annual=[entry(x) for x in rows if 330<=duration(x)<=400]
        quarters=[entry(x) for x in rows if 70<=duration(x)<=110]
        # YTD-to-quarter: require same original fiscal start, concept and unit,
        # consecutive cumulative durations and a comparable filing basis.
        if name!="diluted_shares":
            for a in rows:
                da=duration(a)
                if not 140<=da<=400:continue
                eligible=[b for b in rows if b["start"]==a["start"] and b["end"]<a["end"] and 70<=duration(a)-duration(b)<=110 and b["filed"]<=a["filed"] and not b.get("form","").endswith("/A") and not a.get("form","").endswith("/A")]
                if not eligible:continue
                b=max(eligible,key=lambda x:x["end"])
                start=(date.fromisoformat(b["end"])+timedelta(days=1)).isoformat()
                if any(x["start"]==start and x["end"]==a["end"] for x in quarters):continue
                # Derived data explicitly provisional; cross-filing revisions
                # cannot be proven comparable by companyfacts alone.
                q=entry(a);q.update(start=start,value=a["value"]-b["value"],basis="derived_ytd_provisional",prior_accession=b.get("accession"),prior_filed=b["filed"])
                quarters.append(q)
        quarters.sort(key=lambda x:(x["end"],x["start"]))
        # TTM only from four contiguous reported standalone quarters.
        reported=[q for q in quarters if q["basis"]=="reported"]
        ttm=[]
        if name!="diluted_shares":
            for i in range(3,len(reported)):
                q=reported[i-3:i+1]
                if all(contiguous(a,b) for a,b in zip(q,q[1:])) and 330<=(date.fromisoformat(q[-1]["end"])-date.fromisoformat(q[0]["start"])).days+1<=400:
                    ttm.append(dict(start=q[0]["start"],end=q[-1]["end"],value=sum(x["value"] for x in q),unit=q[0]["unit"],basis="four_reported_quarters",accessions=[x["accession"] for x in q],filed=max(x["filed"] for x in q)))
        out[name]={"annual":annual,"quarterly":quarters,"ttm":ttm}
    return out
