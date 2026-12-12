"""Bounded SEC text evidence acquisition, cached by exact filing accession.
Extract evidence candidates, not machine-certified business judgments.
"""
import re,time,threading
from html.parser import HTMLParser
from datetime import date
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from urllib.parse import urlparse
from .sources import sec_agent
VERSION="sec-material-evidence-v1"
_lock=threading.Lock()
_next=0.
class TextBlocks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.blocks=[];self.parts=[];self.hidden=0
    def flush(self):
        t=re.sub(r"\s+"," "," ".join(self.parts)).strip();self.parts=[]
        if 70<=len(t)<=8000:self.blocks.append(t)
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","ix:hidden","ix:header"):self.hidden+=1
        if tag in ("p","div","tr","br","li","h1","h2","h3"):self.flush()
    def handle_endtag(self,tag):
        if tag in ("script","style","ix:hidden","ix:header"):self.hidden=max(0,self.hidden-1)
        if tag in ("p","div","tr","li","h1","h2","h3"):self.flush()
    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)
PATTERNS={
    "business":r"\b(our business|we provide|we operate|we offer|our principal|our products|our services|our segments)\b",
    "competition":r"\b(competi(?:tion|tive|tors)|market share|barriers to entry)\b",
    "risk":r"\b(risk|adverse|uncertaint(?:y|ies))\b",
    "drivers":r"\b(revenue|premiums?|net interest income|operating margin|claims|capital expenditures|investment income|cash flow)\b",
    "outlook":r"\b(outlook|guidance|we expect|we anticipate|we project|we intend)\b",
    "capital":r"\b(capital requirements|regulatory capital|share repurchase|dividend|capital allocation)\b"}
def excerpts(raw):
    p=TextBlocks();p.feed(raw);p.flush();out={}
    for k,pattern in PATTERNS.items():
        ranked=[]
        for b in p.blocks:
            hit=re.search(pattern,b,re.I)
            if not hit:continue
            # Keep short contiguous evidence and rank by keyword density,
            # not sentiment. Avoid claiming the most material passage.
            if re.search(r"forward-looking statements|table of contents",b,re.I) and k=="outlook":continue
            count=len(re.findall(pattern,b,re.I))
            start=max(0,hit.start()-45)
            snippet=b[start:start+280].strip()
            if snippet and snippet not in [x[1] for x in ranked]:ranked.append((count,snippet))
        out[k]=[x[1] for x in sorted(ranked,key=lambda x:-x[0])[:2]]
    return out
def read_sec(url):
    global _next
    p=urlparse(url)
    if p.scheme!="https" or p.netloc!="www.sec.gov" or not re.fullmatch(r"/Archives/edgar/data/\d+/\d{18}/[A-Za-z0-9._-]+",p.path) or p.query or p.fragment:raise ValueError("invalid primary filing URL")
    # Global pacing across ANALYZE workers, plus SEC's own limits. No bypass.
    with _lock:
        delay=max(0,_next-time.monotonic())
        if delay:time.sleep(delay)
        _next=time.monotonic()+.5
    try:
        with urlopen(Request(url,headers={"User-Agent":sec_agent(),"Accept":"text/html"}),timeout=25) as res:
            if urlparse(res.geturl()).netloc!="www.sec.gov":raise ValueError("unexpected SEC redirect")
            raw=res.read(20_000_001)
            if len(raw)>20_000_000:raise ValueError("filing exceeds bounded text parser")
            return raw.decode("utf-8",errors="replace")
    except HTTPError as e:
        if e.code==429:
            with _lock:_next=max(_next,time.monotonic()+60)
        raise RuntimeError("SEC filing HTTP "+str(e.code)) from None
    except (URLError,TimeoutError):raise RuntimeError("SEC filing connection failed") from None

def collect(refs,prior,day,reader=read_sec):
    prior=prior or {};docs={};errors={}
    refs=refs or {}
    # Annual and most recent interim. Material event references preserved,
    # not represented as reviewed guidance or earnings exhibits.
    for role in ("annual","interim"):
        ref=refs.get(role)
        if not ref:continue
        if not ref.get("filed") or ref["filed"]>day.isoformat():continue
        old=(prior.get("documents") or {}).get(role,{})
        if prior.get("version")==VERSION and old.get("accession")==ref["accession"] and old.get("url")==ref["url"] and old.get("status")=="EXTRACTED":
            docs[role]=old;continue
        try:
            e=excerpts(reader(ref["url"]))
            if not any(e.values()):raise ValueError("no readable material passages")
            docs[role]=dict(ref,status="EXTRACTED",passages=e)
        except (ValueError,RuntimeError,OSError,KeyError,TypeError) as exc:errors[role]=str(exc)[:150]
    annual=docs.get("annual",{}).get("passages",{})
    complete=all(annual.get(k) for k in ("business","competition","risk","drivers")) and (not refs.get("interim") or "interim" in docs)
    return dict(version=VERSION,status="EXTRACTED_EVIDENCE" if complete else "EVIDENCE_INCOMPLETE",documents=docs,errors=errors,
        event_references=refs.get("events",[]),event_count=refs.get("event_count",0),limitations="Keyword-selected source passages; no semantic certification, no numeric guidance extraction or full event-exhibit review.")
