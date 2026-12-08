"""Headline-only triage. Never invent sentiment or thesis impact."""
import re
PATTERNS={
"earnings_or_guidance":r"\b(earnings|quarterly results|guidance|forecast|outlook|profit warning)\b",
"capital_structure":r"\b(dividend|buyback|offering|debt|refinanc|bankrupt|dilution)",
"corporate_action":r"\b(acquisition|merger|spinoff|spin-off|takeover|asset sale)\b",
"regulatory_or_legal":r"\b(lawsuit|investigation|regulator|antitrust|FDA|SEC|settlement|recall)\b",
"operations":r"\b(plant|factory|contract|launch|production|layoff|restructuring)\b"}
def triage(items):
    result=[]
    for x in items:
        headline=x.get("headline") or ""
        tags=[k for k,v in PATTERNS.items() if re.search(v,headline,re.I)]
        result.append(dict(headline=headline,url=x.get("url"),published=x.get("published"),event_candidates=tags or ["other"],sentiment="UNASSESSED",thesis_impact="UNASSESSED",materiality="REVIEW" if tags else "UNKNOWN",evidence_level="headline_only"))
    return result
