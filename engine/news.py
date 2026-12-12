"""Public RSS collection; feed coverage is not guaranteed to be 90 days."""
import hashlib,xml.etree.ElementTree as ET
from datetime import timedelta,timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode,urlsplit,urlunsplit
from .sources import fetch
def news_id(link):
    p=urlsplit(link)
    if p.scheme not in {"http","https"} or not p.netloc:raise ValueError("invalid news URL")
    # Retain query parameters: they may be article identity.
    return hashlib.sha256(urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path,p.query,"")).encode()).hexdigest()
def parse_feed(xml,day):
    out=[]
    for x in ET.fromstring(xml).findall("./channel/item"):
        try:
            link=x.findtext("link");published=parsedate_to_datetime(x.findtext("pubDate")).astimezone(timezone.utc)
            if not day-timedelta(days=89)<=published.date()<=day:continue
            out.append(dict(id=news_id(link),url=link,headline=x.findtext("title"),published=published.isoformat(),source=x.findtext("source") or "Yahoo Finance RSS"))
        except (ValueError,TypeError,AttributeError):continue
    return out
def collect_news(s,r,day):
    k="news/"+r["id"]
    if hasattr(s,"news_ids"):
        # The production database already retains old rows and expires
        # 90-day history. Only IDs are needed for exact new/retained counts.
        known=set(s.news_ids(r["id"],day))
        url="https://feeds.finance.yahoo.com/rss/2.0/headline?"+urlencode(dict(s=r["ticker"].replace(".","-"),region="US",lang="en-US"))
        try:rows=parse_feed(fetch(url,"Investment research",json_body=False,interval=1),day)
        except ET.ParseError as e:raise ValueError("invalid RSS response") from e
        incoming={x["id"]:x for x in rows}
        if incoming:s.put(k,sorted(incoming.values(),key=lambda x:x["published"]))
        return dict(new=len(set(incoming)-known),retained=len(known|set(incoming)),coverage="available RSS only")
    old=s.get(k,[])
    url="https://feeds.finance.yahoo.com/rss/2.0/headline?"+urlencode(dict(s=r["ticker"].replace(".","-"),region="US",lang="en-US"))
    old=[x for x in old if x["published"][:10]>=(day-timedelta(days=89)).isoformat()]
    s.put(k,old)
    try:rows=parse_feed(fetch(url,"Investment research",json_body=False,interval=1),day)
    except ET.ParseError as e:raise ValueError("invalid RSS response") from e
    merged={x["id"]:x for x in old if x["published"][:10]>=(day-timedelta(days=89)).isoformat()}
    before=len(merged)
    for x in rows:merged[x["id"]]=x
    s.put(k,sorted(merged.values(),key=lambda x:x["published"]))
    return dict(new=len(merged)-before,retained=len(merged),coverage="available RSS only")
