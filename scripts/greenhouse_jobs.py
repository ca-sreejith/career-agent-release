"""Public Greenhouse job-board GET adapter, initially preview-only."""
import hashlib
import html
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request,urlopen
from scripts.preview_jobs import clean,timestamp,QUAL
from scripts.delivery_rules import commerce_match,required_ca,fresh
from scripts.employer_qualifications import classify
from scripts.lever_jobs import INDIA
from scripts.youth4work import FEE

def normalise(row,board,now):
    title=clean(row.get("title"))
    company=board["company"]
    location=clean((row.get("location") or {}).get("name"))
    url=clean(row.get("absolute_url"))
    u=urlsplit(url)
    if not INDIA.search(location) or u.scheme!="https" or u.hostname not in {"boards.greenhouse.io","job-boards.greenhouse.io"} or u.username or u.password:
        return None
    if not re.fullmatch(r"/"+re.escape(board["slug"])+r"/jobs/\d+/?",u.path,re.I):
        return None
    posted=timestamp(row.get("first_published"))
    # updated_at is not the original posting date.
    if not posted or not fresh({"date":posted.date().isoformat(),"posted_at":posted.isoformat()},now):
        return None
    raw=html.unescape(str(row.get("content") or ""))
    body=clean(re.sub(r"<[^>]+>"," ",raw))
    eligibility=classify(title,raw)
    if not eligibility["qualifications"] or FEE.search(body):
        return None
    key=hashlib.sha256((title.casefold()+"|"+company.casefold()+"|"+location.casefold()).encode()).hexdigest()
    return dict(key=key,title=title[:200],company=company[:150],geo=location[:150],
                date=posted.date().isoformat(),date_label="Posted",posted_at=posted.isoformat(),
                link=url,qualifications=eligibility["qualifications"],
                eligibility_requirements=eligibility["eligibility_requirements"],eligibility_fingerprint=eligibility["eligibility_fingerprint"],
                ca_required=eligibility["ca_required"],kind="See employer listing",level="See employer listing",
                source="Employer via Greenhouse",remote="remote" in location.casefold())

def collect(now,boards):
    found={}
    failed=0
    for board in boards:
        try:
            slug=board["slug"]
            if not re.fullmatch(r"[A-Za-z0-9_-]+",slug):
                raise ValueError("Invalid board slug")
            url="https://boards-api.greenhouse.io/v1/boards/"+slug+"/jobs?content=true"
            req=Request(url,headers={"Accept":"application/json","User-Agent":"CareerAgent/0.7"})
            with urlopen(req,timeout=8) as response:
                data=json.load(response)
            if not isinstance(data.get("jobs"),list):
                raise ValueError("Invalid board response")
            for row in data["jobs"]:
                job=normalise(row,board,now)
                if job:
                    found[job["key"]]=job
            print("Greenhouse "+slug+": "+str(len(data["jobs"]))+" open listings checked.")
        except (OSError,ValueError,TypeError,AttributeError) as exc:
            failed+=1
            print("Greenhouse "+board["slug"]+": "+type(exc).__name__)
        time.sleep(1.2)
    if boards and failed==len(boards):
        raise RuntimeError("All Greenhouse boards failed")
    return list(found.values())
