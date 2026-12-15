"""Preserve XBRL facts and provenance; do not infer quarters from YTD."""
from datetime import date
from math import isfinite

FACT_SCHEMA_VERSION="valuation-facts-v4-metric-coverage"
TAGS={
"RevenueFromContractWithCustomerExcludingAssessedTax","Revenues","SalesRevenueNet",
"NetIncomeLoss","ProfitLoss","OperatingIncomeLoss","Assets","Liabilities",
"StockholdersEquity","StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
"LongTermDebt","LongTermDebtNoncurrent","LongTermDebtCurrent","ShortTermBorrowings",
"CashAndCashEquivalentsAtCarryingValue","NetCashProvidedByUsedInOperatingActivities",
"PaymentsToAcquirePropertyPlantAndEquipment","WeightedAverageNumberOfDilutedSharesOutstanding",
"CommonStockSharesOutstanding","InterestExpense","IncomeTaxExpenseBenefit",
"ProceedsFromIssuanceOfLongTermDebt","RepaymentsOfLongTermDebt","ProceedsFromRepaymentsOfShortTermDebt",
"CommonStockDividendsPerShareDeclared","PaymentsOfDividendsPerShare","PurchaseOfPropertyAndEquipment",
"PreferredStockValue","PreferredStockCarryingValue","MinorityInterest",
"WeightedAverageNumberOfSharesOutstandingBasic","DebtCurrent","InterestAndDebtExpense",
"EntityCommonStockSharesOutstanding","EarningsPerShareBasic","EarningsPerShareDiluted",
"DepreciationDepletionAndAmortization","DepreciationDepletionAndAmortizationPropertyPlantAndEquipment",
"Depreciation","AmortizationOfIntangibleAssets","AccountsReceivableNetCurrent","InventoryNet","AccountsPayableCurrent",
"OperatingLeaseLiabilityCurrent","OperatingLeaseLiabilityNoncurrent","PaymentsForRepurchaseOfCommonStock","PaymentsOfDividendsCommonStock",
"PremiumsEarnedNet","PremiumsEarned","PolicyholderBenefitsAndClaimsIncurredNet","BenefitsLossesAndExpenses","NetInvestmentIncome","InvestmentIncomeNet",
"InterestIncomeExpenseNet","ProvisionForLoanLeaseAndOtherLosses","ProvisionForCreditLosses","NoninterestIncome","NoninterestExpense",
"OperatingExpenses","IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
"NetIncomeLossAvailableToCommonStockholdersBasic","NetIncomeLossAvailableToCommonStockholdersDiluted",
 "FinancingReceivableRecordedInvestmentNonaccrualStatus","FinancingReceivableExcludingAccruedInterestBeforeAllowanceForCreditLoss","UnderwritingIncomeLoss"
}
FORMS={"10-K","10-Q","20-F","40-F","10-K/A","10-Q/A","20-F/A","40-F/A","6-K","6-K/A"}

def extract_facts(payload, source, earliest, as_of):
    start_limit=date.fromisoformat(earliest)
    cutoff=date.fromisoformat(as_of)
    out=[]
    invalid=0
    for taxonomy,tags in (payload.get("facts") or {}).items():
        if taxonomy not in ("us-gaap","ifrs-full","dei"):
            continue
        for tag,info in tags.items():
            # IFRS concepts retained for subsequent mapping rather than guessed.
            if taxonomy!="ifrs-full" and tag not in TAGS:
                continue
            for unit,items in (info.get("units") or {}).items():
                for fact in items:
                    if fact.get("form") not in FORMS:
                        continue
                    try:
                        end=date.fromisoformat(fact["end"])
                        filed=date.fromisoformat(fact["filed"])
                        start=date.fromisoformat(fact["start"]) if fact.get("start") else None
                        val=fact["val"]
                        if not isinstance(val,(float,int)) or isinstance(val,bool) or not isfinite(val) or (start and start>end) or filed<end:
                            raise ValueError("invalid fact")
                    except (KeyError,ValueError,TypeError,OverflowError):
                        invalid+=1
                        continue
                    if not start_limit<=end<=cutoff or filed>cutoff:
                        continue
                    out.append(dict(taxonomy=taxonomy,tag=tag,unit=unit,value=val,
                                    start=fact.get("start"),end=fact["end"],filed=fact["filed"],
                                    form=fact["form"],accession=fact.get("accn"),fy=fact.get("fy"),
                                    fp=fact.get("fp"),frame=fact.get("frame"),source=source))
    # Multiple restatements and reported durations are preserved.
    return dict(facts=out,invalid_facts=invalid,cik=payload.get("cik"),entity=payload.get("entityName"),
                source=source,normalization_status="raw_facts_only")
