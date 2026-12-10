import os
import re
import html
import math
from urllib.parse import urlparse

import feedparser

DEFAULT_FEEDS=[u.strip() for u in os.getenv("NEWS_FEEDS","https://feeds.finance.yahoo.com/rss/2.0/headline?s=BTC-USD&region=US&lang=en-US").split(",") if u.strip()]


def _clean_title(value):
    text=html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    return re.sub(r"\s+", " ", text).strip()


def headlines(feeds=None,limit=20):
    limit=max(1,min(int(limit),100))
    items=[];errors=[];seen=set();duplicates_removed=0;low_quality_removed=0
    feed_list=list(feeds or DEFAULT_FEEDS)
    per_feed_limit=max(1,math.ceil(limit/max(len(feed_list),1)))
    for url in feed_list:
        try:
            parsed=feedparser.parse(url)
            if getattr(parsed,"bozo",False) and getattr(parsed,"bozo_exception",None):
                errors.append(f"{urlparse(url).netloc}: {type(parsed.bozo_exception).__name__}")
            for entry in parsed.entries[:per_feed_limit]:
                title=_clean_title(entry.get("title",""))
                normalized=re.sub(r"[^a-z0-9]+"," ",title.casefold()).strip()
                link=str(entry.get("link","")).strip()
                if len(title)<18 or len(normalized.split())<3 or not link:
                    low_quality_removed+=1
                    continue
                if normalized in seen:
                    duplicates_removed+=1
                    continue
                seen.add(normalized)
                items.append({"title":title,"link":link,
                    "published":entry.get("published",""),
                    "source":urlparse(url).netloc.lower(),
                    "quality":"complete" if entry.get("published") else "partial"})
                if len(items)>=limit:
                    break
        except Exception as exc:
            errors.append(f"{urlparse(url).netloc}: {type(exc).__name__}")
        if len(items)>=limit:
            break
    return {"items":items[:limit],"errors":errors,
            "duplicates_removed":duplicates_removed,
            "low_quality_removed":low_quality_removed,
            "quality_policy":"Deduplicates normalized titles and removes incomplete/very short entries. This is metadata quality triage, not fact checking."}
