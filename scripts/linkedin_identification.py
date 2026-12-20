"""Normalize LinkedIn vacancy records obtained from a permitted source.

No network requests, authentication, cookies, or scraping. Discovery remains
disabled until a source with appropriate access and reuse rights is configured.
"""
import datetime as dt
import re
import html
from urllib.parse import urlsplit, unquote
from scripts.preview_jobs import clean, timestamp, QUAL
from scripts.delivery_rules import commerce_match, required_ca, fresh
from scripts.lever_jobs import INDIA
from scripts.youth4work import FEE

def job_id(url="", urn=""):
    """Use stable numeric posting identity, rejecting foreign hosts and mismatches."""
    ids = set()
    if urn:
        match = re.fullmatch(r"urn:li:jobPosting:(\d+)", str(urn))
        if not match:
            return None
        ids.add(match.group(1))
    if url:
        try:
            u = urlsplit(str(url))
            if u.scheme != "https" or u.hostname not in {"linkedin.com","www.linkedin.com","in.linkedin.com"} or u.username or u.password or u.port not in {None,443}:
                return None
            path = unquote(u.path).rstrip("/")
            match = re.fullmatch(r"/jobs/view/(?:[^/]+-)?(\d+)",path)
            if not match:
                return None
            ids.add(match.group(1))
        except ValueError:
            return None
    return next(iter(ids)) if len(ids)==1 else None

def normalise(row, now):
    """Accept JobSpy-like or watcher-like records; unknown dates stay unknown."""
    if not isinstance(row,dict):
        return None
    link = clean(row.get("job_url") or row.get("url") or row.get("link"))
    ident = job_id(link,clean(row.get("urn") or row.get("entity_urn")))
    given = clean(row.get("job_id") or row.get("id"))
    if given:
        m = re.fullmatch(r"(?:li-|linkedin:)?(\d+)",given)
        if not m or not ident or m.group(1)!=ident:
            return None
    if not ident:
        return None
    title = clean(row.get("title"))
    company = clean(row.get("company_name") or row.get("company"))
    location = clean(row.get("location") or row.get("place"))
    if not title or not company or company.casefold() in {"unknown","n/a"} or not INDIA.search(location):
        return None
    raw = html.unescape(str(row.get("description_html") or row.get("description") or ""))
    body = clean(re.sub(r"<[^>]+>"," ",raw))
    if not commerce_match(title,body) or FEE.search(body):
        return None
    date = row.get("date_posted") or row.get("date")
    posted = timestamp(date)
    if not posted:
        return None
    source_date = str(date)
    if not fresh({"date":posted.date().isoformat(),"posted_at":source_date},now):
        return None
    if row.get("status") and str(row["status"]).casefold() not in {"active","published","open"}:
        return None
    return dict(key="linkedin:"+ident, source_job_id=ident,
                title=title[:200],company=company[:150],geo=location[:150],
                date=posted.date().isoformat(),posted_at=source_date,date_label="Posted",
                link="https://www.linkedin.com/jobs/view/"+ident+"/",
                qualifications=[name for name,pattern in QUAL.items() if re.search(pattern,title+" "+body,re.I)],
                ca_required=required_ca(title,raw),
                level=clean(row.get("job_level"))[:100] or "See listing",
                kind=clean(row.get("job_type"))[:100] or "See listing",
                source="LinkedIn (permitted record)", remote=False)

def identify_records(rows,now):
    found={}
    for row in rows:
        record=normalise(row,now)
        if record:
            found.setdefault(record["key"],record)
    return list(found.values())
