"""Material-driver model with a single evidence standard for the full universe."""
from datetime import date
from .auto_valuation import number,rates
from .valuation_extended import annual_series,bridge,LABELS
from .valuation_quality import share_unit_guard
from .macro_inputs import validate
from .valuation import dcf
from .analytics import value_model
VERSION="deep-material-drivers-v1"
OPERATING={"general","growth","cyclical"}
FINANCIAL={"bank","insurance","brokerage"}

def sourced(x,day,max_age=365):
    if not isinstance(x,dict) or x.get("verified") is not True or not x.get("rationale"):raise ValueError("verified evidence and rationale required")
    if not isinstance(x.get("sources"),list) or not x["sources"] or not all(isinstance(u,str) and u.startswith("https://") for u in x["sources"]):raise ValueError("specific evidence URLs required")
    if not 0<=(day-date.fromisoformat(x["as_of"])).days<=max_age:raise ValueError("research evidence stale or future dated")
    return x
def assumption(scenario,name,day,scalar=False):
    x=sourced(scenario.get(name),day);a=x.get("value")
    if scalar:
        if not number(a):raise ValueError("invalid assumption "+name)
    elif isinstance(a,dict) and set(a)=={"year1","year5"} and all(number(a[k]) for k in a):
        # Explicitly sourced endpoints with a documented linear transition.
        # No hidden defaults or requiring fifteen manually entered annual points.
        a=[a["year1"]+(a["year5"]-a["year1"])*i/4 for i in range(5)]
    elif not isinstance(a,list) or len(a)!=5 or not all(number(z) for z in a):raise ValueError("five annual values or sourced year1/year5 anchors required: "+name)
    return a
def historical_context(stock,profile,facts,day):
    # Compact actual financial context; archive retains complete raw provenance.
    defs={"revenue":(["Revenues","RevenueFromContractWithCustomerExcludingAssessedTax","SalesRevenueNet","Revenue"],False,"USD"),"net_income":(["NetIncomeLoss","ProfitLoss"],False,"USD"),"equity":(["StockholdersEquity","Equity"],True,"USD"),"operating_income":(["OperatingIncomeLoss","ProfitLossFromOperatingActivities"],False,"USD"),"cfo":(["NetCashProvidedByUsedInOperatingActivities","CashFlowsFromUsedInOperatingActivities"],False,"USD"),"capex":(["PaymentsToAcquirePropertyPlantAndEquipment","PurchaseOfPropertyPlantAndEquipment"],False,"USD"),"shares":(["WeightedAverageNumberOfDilutedSharesOutstanding","DilutedWeightedAverageShares"],False,"shares")}
    if profile=="insurance":defs.update(premiums=(["PremiumsEarnedNet","PremiumsEarned"],False,"USD"),claims=(["PolicyholderBenefitsAndClaimsIncurredNet","BenefitsLossesAndExpenses"],False,"USD"),investment_income=(["NetInvestmentIncome"],False,"USD"))
    elif profile=="bank":defs.update(net_interest_income=(["InterestIncomeExpenseNet"],False,"USD"),credit_loss=(["ProvisionForLoanLeaseAndOtherLosses"],False,"USD"))
    facts=[x for x in facts if x.get("filed","")<=day.isoformat() and x.get("end","")<=day.isoformat()]
    maps={k:annual_series(facts,t,unit,inst) for k,(t,inst,unit) in defs.items()}
    return dict(profile=profile,sic=stock.get("sic"),series={k:[dict(period=d,value=r["value"],tag=r["tag"],unit=r["unit"],accession=r.get("accession"),filed=r["filed"]) for d,r in sorted(rows.items())] for k,rows in maps.items() if rows},missing=[k for k,rows in maps.items() if not rows])

def capital_basis(q,facts,day):
    c=sourced(q.get("capital_basis"),day,180);shares=c.get("shares")
    if not number(shares) or shares<=0 or c.get("currency")!="USD" or c.get("stock_id")!=q.get("stock_id"):raise ValueError("verified USD listed share count required")
    ref=c.get("share_reference") or {}
    if not number(ref.get("value")) or ref["value"]<=0 or not ref.get("accession") or not any(x.get("accession")==ref["accession"] and x.get("tag")==ref.get("tag") and x.get("end")==ref.get("period") and x.get("unit")=="shares" and x.get("value")==ref["value"] for x in facts):raise ValueError("share reference does not reconcile to stored facts")
    if not .5<=shares/ref["value"]<=2:sourced(c.get("share_basis_adjustment"),day,180)
    # Material balance/revenue inputs need their own reported reference.
    for key in ("revenue","common_equity","debt","cash","cost_debt","capital_weight_equity"):
        if key in c:
            if not number(c[key]):raise ValueError("invalid capital input "+key)
            item=sourced((c.get("input_evidence") or {}).get(key),day,180)
            if item.get("value")!=c[key]:raise ValueError("capital evidence mismatch "+key)
    if not c.get("period_end") or not 0<=(day-date.fromisoformat(c["period_end"])).days<=550:raise ValueError("financial basis stale")
    return c
def discount(stock,market,benchmark,macro,day,q,industry):
    validate(macro,day)
    try:
        ke,b,n=rates(market,benchmark,day,macro)
        return ke,dict(beta=b,beta_months=n,beta_basis="issuer vs SPY matched monthly returns")
    except (ValueError,KeyError,TypeError):
        x=sourced(q.get("industry_beta") or industry.get("beta"),day)
        b=x.get("value")
        if not number(b) or b<=0 or x.get("sic")!=str(stock.get("sic") or ""):raise ValueError("matched industry beta required")
        return macro["risk_free"]+b*macro["equity_risk_premium"],dict(beta=b,beta_basis=x)
def residual(eq,ni,payout,ke,g,shares):
    if not 0<ke<1 or not -1<g<ke or eq<=0 or shares<=0:raise ValueError("invalid residual-income basis")
    book=eq;pv=eq;p=[]
    for i,(income,dist) in enumerate(zip(ni,payout),1):
        if dist<0:raise ValueError("negative distributions; financing needs explicit model")
        ri=income-ke*book;ending=book+income-dist
        if ending<=0:raise ValueError("nonpositive projected common equity")
        p.append(dict(year=i,opening_equity=book,net_income=income,distributions=dist,ending_equity=ending,residual_income=ri,roe=income/book))
        pv+=ri/(1+ke)**i;book=ending
    roe=p[-1]["roe"]
    if roe<=0 or g>roe:raise ValueError("unsupported terminal ROE/growth")
    tv=(roe-ke)*book/(ke-g)
    value=(pv+tv/(1+ke)**len(ni))/shares
    if not number(value) or value<=0:raise ValueError("nonpositive residual equity value")
    return value,p

def model(stock,profile,facts,market,benchmark,day,macro,issuer_count,config,industry=None):
    industry=industry or {};q=sourced(config.get("deep_research"),day,180)
    if q.get("stock_id")!=stock.get("id") or q.get("profile")!=profile:raise ValueError("research identity/profile mismatch")
    if not all(q.get(k) for k in ("business_model","competitive_position","material_risks","driver_rationale")):raise ValueError("business, competitive position, material risks and driver rationale required")
    filing=max((x.get("filed","") for x in facts if x.get("filed","")<=day.isoformat()),default="")
    if not filing or q["as_of"]<filing:raise ValueError("research predates latest stored filing")
    share_unit_guard(facts)
    _,_,share_bridge,_=bridge(stock,facts,day,issuer_count,config)
    c=capital_basis(q,facts,day);shares=c["shares"]
    method=q.get("method")
    # Reuse reviewed industry evidence; it never replaces issuer assumptions.
    if industry.get("outlook"):sourced(industry["outlook"],day)
    ke,beta=discount(stock,market,benchmark,macro,day,q,industry)
    results={};projections={};sensitivity={};scenarios=q.get("scenarios",{})
    def one(label,shift=0):
        z=scenarios.get(label,{});g=assumption(z,"terminal_growth",day,True)
        if method=="FCFF" and profile in OPERATING:
            rev,debt,cash,kd,eq=[c.get(k) for k in ("revenue","debt","cash","cost_debt","capital_weight_equity")]
            if not all(number(x) for x in (rev,debt,cash,kd,eq)) or rev<=0 or min(debt,cash,kd)<0 or eq<=0 or kd>=1:raise ValueError("verified operating capital bridge required")
            growth,margin,tax,da,capex,wc=[assumption(z,k,day) for k in ("revenue_growth","ebit_margin","tax_rate","depreciation_pct_revenue","capex_pct_revenue","delta_nwc_pct_revenue")]
            if any(not -1<x<2 for x in growth+margin+wc) or any(not 0<=x<=1 for x in tax+da+capex):raise ValueError("invalid operating ratios")
            wacc=(eq*ke+debt*kd*(1-tax[-1]))/(eq+debt)+shift
            flows=[];p=[]
            for i in range(5):
                rev*=1+growth[i];ebit=rev*margin[i];nopat=ebit*(1-tax[i]);flow=nopat+rev*(da[i]-capex[i]-wc[i]);flows.append(flow)
                p.append(dict(year=i+1,revenue=rev,ebit=ebit,nopat=nopat,depreciation=rev*da[i],capex=rev*capex[i],delta_nwc=rev*wc[i],fcff=flow))
            roic=assumption(z,"terminal_roic",day,True)
            if roic<=0 or g>=wacc or g>roic or (g>0 and (p[-1]["nopat"]<=0 or (p[-1]["capex"]+p[-1]["delta_nwc"]-p[-1]["depreciation"])/p[-1]["nopat"]<g/roic-.01)):raise ValueError("terminal reinvestment not supported")
            return dcf(flows,wacc,g,shares,kind="FCFF",net_debt=debt-cash),p,wacc
        if method=="residual_income" and profile in FINANCIAL:
            opening=c.get("common_equity")
            if not number(opening) or opening<=0:raise ValueError("verified common equity required")
            # Source-backed USD amounts. No assumed historical median ROE.
            keys=("premiums","claims","investment_income","operating_expenses","other_pretax_income") if profile=="insurance" else ("net_interest_income","fee_income","credit_losses","operating_expenses","other_pretax_income") if profile=="bank" else ("net_interest_income","fee_income","trading_income","operating_expenses","other_pretax_income")
            d={k:assumption(z,k,day) for k in keys}
            tax=assumption(z,"tax_rate",day);payout=assumption(z,"common_distributions",day)
            if any(not 0<=t<=1 for t in tax) or any(x<0 for x in d["operating_expenses"]):raise ValueError("invalid equity forecast")
            ni=[]
            for i in range(5):
                if profile=="insurance":
                    if min(d["premiums"][i],d["claims"][i])<0:raise ValueError("invalid insurance inputs")
                    pre=d["premiums"][i]-d["claims"][i]+d["investment_income"][i]-d["operating_expenses"][i]+d["other_pretax_income"][i]
                elif profile=="bank":
                    if d["credit_losses"][i]<0:raise ValueError("invalid credit losses")
                    pre=d["net_interest_income"][i]+d["fee_income"][i]-d["credit_losses"][i]-d["operating_expenses"][i]+d["other_pretax_income"][i]
                else:pre=d["net_interest_income"][i]+d["fee_income"][i]+d["trading_income"][i]-d["operating_expenses"][i]+d["other_pretax_income"][i]
                ni.append(pre*(1-tax[i]))
            val,p=residual(opening,ni,payout,ke+shift,g,shares)
            for i,row in enumerate(p):row.update({k:d[k][i] for k in keys},tax_rate=tax[i])
            return val,p,ke+shift
        allowed={"reit":{"AFFO","NAV"},"crypto":{"NAV"},"cyclical":{"normalized_earnings"},"growth":{"EV_SALES","FCFE"},"general":{"EV_SALES","SOTP","DDM","FCFE"}}
        if method not in allowed.get(profile,set()):raise ValueError("unsupported profile/method; specialist evidence required")
        reviewed=sourced(z.get("specialist_model"),day,180);x=reviewed.get("value",{})
        if not isinstance(x,dict):raise ValueError("specialist model required")
        if method in ("NAV","SOTP","EV_SALES","FCFE") and x.get("shares")!=shares:raise ValueError("specialist share basis mismatch")
        if shift:
            if method not in ("FCFE","DDM"):return None,[],None
            x=dict(x,discount_rate=x["discount_rate"]+shift)
        if method in ("FCFE","DDM") and x.get("discount_rate")!=ke+shift:raise ValueError("specialist cost of equity mismatch")
        m=dict(method=method,sources=reviewed["sources"],share_basis="verified listed shares",scenarios={k:x for k in LABELS})
        return value_model(m)[label],[],x.get("discount_rate")
    for label in LABELS:
        val,proj,k=one(label);results[label]=val;projections[label]=dict(years=proj,discount_rate=k)
    if not results["bear"]<=results["base"]<=results["bull"]:raise ValueError("scenario economics not ordered")
    for shift in (-.01,.01):
        try:sensitivity[str(shift)]=one("base",shift)[0]
        except (ValueError,KeyError,TypeError,ZeroDivisionError):sensitivity[str(shift)]=None
    price=max((x for x in market if number(x.get("close")) and x["close"]>0),key=lambda x:x["price_date"],default={}).get("close")
    if price and any(x/price>100 for x in results.values()):raise ValueError("VALUATION_SCALE_REVIEW: value over 100x observed price")
    cross=None
    if q.get("supporting_valuation"):
        x=sourced(q["supporting_valuation"],day,180)
        if not number(x.get("value")) or x["value"]<=0 or not x.get("method"):raise ValueError("invalid supporting valuation")
        cross=dict(method=x["method"],value=x["value"],sources=x["sources"],rationale=x["rationale"],difference_vs_primary=x["value"]/results["base"]-1)
    return dict(method=method,scenarios=results,projections=projections,sensitivity=sensitivity,supporting_valuation=cross,capital_basis=c,share_bridge=share_bridge,macro=macro,**beta,research=q,industry_context=industry,period_end=c["period_end"],sources=list(dict.fromkeys(q["sources"]+c["sources"]+[macro["source"]])),decision_ready=False,limitations=["review source accuracy and intervening developments","no automatic trade or calibrated probabilities"])
