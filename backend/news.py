import os
import feedparser

DEFAULT_FEEDS=[u.strip() for u in os.getenv("NEWS_FEEDS","https://feeds.finance.yahoo.com/rss/2.0/headline?s=BTC-USD&region=US&lang=en-US").split(",") if u.strip()]

def headlines(feeds=None,limit=20):
    items=[];errors=[]
    for url in (feeds or DEFAULT_FEEDS):
        try:
            parsed=feedparser.parse(url)
            for e in parsed.entries[:limit]:
                items.append({"title":e.get("title",""),"link":e.get("link",""),"published":e.get("published",""),"source":url})
        except Exception as exc:errors.append(str(exc))
    return {"items":items[:limit],"errors":errors}
