"""India job discovery through Youth4work's public read-only API."""
import datetime as dt
import hashlib
import html
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from scripts.preview_jobs import ROLE, QUAL, clean, timestamp
from scripts.delivery_rules import required_ca, commerce_match, fresh

BASE = "https://mcp.youth4work.com/api/v1/public/tools/"
QUERIES = ("accountant", "finance", "B.Com", "MBA", "chartered accountant", "M.Com",
           "BBA", "CMA", "ACCA", "company secretary", "audit", "tax", "payroll", "banking",
           "business analyst", "marketing", "human resources", "procurement",
           "sales", "commerce", "articleship", "semi qualified CA", "CA finalist", "CA fresher", "industrial training")
EXTRA_ROLE = re.compile(r"\b(?:accounts?\s+(?:assistant|officer|manager|associate|intern|trainee|clerk)|data analyst|business development|credit|company secretary|financial|operations executive|finance intern|chartered accountant|semi[-\s]+qualified ca|ca finalist|ca fresher|ca inter)\b",re.I)
FEE = re.compile(r"\b(?:application|registration|recruitment|training|processing)\s+fee\b|\bsecurity deposit\b",re.I)

def call(tool, params, timeout=8):
    req = Request(BASE+tool, data=json.dumps(params).encode(), method="POST",
                  headers={"Content-Type":"application/json","Accept":"application/json","User-Agent":"CareerAgent/0.3"})
    with urlopen(req, timeout=timeout) as response:
        result = json.load(response)
    if not isinstance(result, dict) or "error" in result:
        raise ValueError("Invalid Youth4work response")
    return result

def normalise(row, now):
    title, company, city = (clean(row.get(k)) for k in ("title","company","city"))
    if not title or not company or not city:
        return None
    if row.get("status") and str(row["status"]).casefold() not in {"active","published","open"}:
        return None
    expiry = timestamp(row.get("expiryDate") or row.get("expiresAt"))
    if expiry and expiry <= now:
        return None
    posted = timestamp(row.get("posted"))
    if not posted or not fresh({"date":posted.date().isoformat(),"posted_at":row["posted"] if isinstance(row["posted"],str) else posted.isoformat()},now):
        return None
    link = clean(row.get("url"))
    u = urlsplit(link)
    if u.scheme != "https" or u.hostname not in {"www.cos.youth4work.com","cos.youth4work.com","www.youth4work.com","youth4work.com"} or "/jobs/" not in u.path.lower() or u.username or u.password:
        return None
    raw_body = "\n".join(str(row.get(k) or "") for k in ("description","summary","skills","courses","preferredCourses"))
    body = html.unescape(re.sub(r"<[^>]+>"," ",raw_body))
    if not commerce_match(title,body,extra=bool(EXTRA_ROLE.search(title))):
        return None
    if FEE.search(body):
        return None
    fingerprint = hashlib.sha256((title.casefold()+"|"+company.casefold()+"|"+city.casefold()).encode()).hexdigest()
    quals = [name for name, pattern in QUAL.items() if re.search(pattern,title+" "+body,re.I)]
    salary = clean(row.get("salaryLakhsPerYear"))
    if not re.fullmatch(r"\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?",salary):
        salary = ""
    return dict(key=fingerprint,title=title[:200],company=company[:150],geo=city[:150],
                date=posted.date().isoformat(),posted_at=row["posted"] if isinstance(row["posted"],str) else posted.isoformat(),date_label="Posted",link=link,qualifications=quals,
                ca_required=required_ca(title,raw_body),expires_at=expiry.isoformat() if expiry else None,
                level=clean(row.get("experienceYears"))[:100] or "Not stated",
                kind=clean(row.get("type"))[:100] or "Not stated",salary=salary,
                source="Youth4work",remote=False)

def collect(now):
    results = {}
    errors = 0
    search_deadline = time.monotonic() + 40
    # Rotate through every search term; bounded runtime must not always starve later queries.
    slot = int(now.timestamp()) // 7200
    offset = (slot * 7) % len(QUERIES)
    for query in QUERIES[offset:] + QUERIES[:offset]:
        remaining = search_deadline - time.monotonic()
        if remaining <= 1:
            print("Youth4work search time budget reached; using collected candidates.")
            break
        try:
            payload = call("search_jobs", {"query":query,"page":1}, timeout=min(8, remaining))
            rows = payload.get("results")
            if not isinstance(rows,list):
                raise ValueError("Missing results")
            for row in rows:
                job = normalise(row,now)
                if job and row.get("id"):
                    results.setdefault(job["key"],row)
        except HTTPError as exc:
            if exc.code == 429:
                raise RuntimeError("Youth4work rate limit; stopping source") from None
            errors += 1
        except (OSError, ValueError, TypeError, AttributeError):
            errors += 1
        time.sleep(1.1)
    if errors and not results:
        raise RuntimeError("All Youth4work search requests failed")
    # Recheck current status and retrieve full details for newest candidates.
    verified = {}
    detail_deadline = time.monotonic() + 40
    for row in sorted(results.values(), key=lambda j:clean(j.get("posted")), reverse=True)[:20]:
        remaining = detail_deadline - time.monotonic()
        if remaining <= 1:
            print("Youth4work detail time budget reached; unverified candidates omitted.")
            break
        try:
            detail = call("get_job",{"job_id":row["id"]}, timeout=min(8, remaining))
            # Support documented flat detail and an explicit job wrapper.
            detail = detail.get("job", detail)
            if not isinstance(detail,dict) or not detail.get("title") or not detail.get("url"):
                raise ValueError("Missing live job detail")
            job = normalise({**row,**detail},now)
            if job:
                verified.setdefault(job["key"],job)
        except HTTPError as exc:
            if exc.code == 429:
                raise RuntimeError("Youth4work rate limit; stopping source") from None
            if exc.code != 400:
                errors += 1
        except (OSError, ValueError, TypeError, AttributeError):
            errors += 1
        time.sleep(1.1)
    print(f"Youth4work: {len(results)} candidates, {len(verified)} live detailed matches, {errors} request/schema errors.")
    if errors:
        raise RuntimeError("Youth4work partial failure; review source before public posting")
    return list(verified.values())
