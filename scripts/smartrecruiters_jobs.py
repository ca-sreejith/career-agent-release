"""SmartRecruiters documented public Posting API, no credentials.

The list is the set of currently active public postings; detail must match
identity, company, location and release date. Release date is the platform's
posting publication date, not an inferred discovery date or job creation date.
"""
import datetime as dt
import hashlib
import html
import json
import re
import time
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
from scripts.preview_jobs import clean,timestamp,QUAL
from scripts.delivery_rules import fresh,commerce_match,required_ca
from scripts.employer_qualifications import classify
from scripts.youth4work import FEE
from scripts.lever_jobs import DEPARTMENT,GENERIC

BASE="https://api.smartrecruiters.com/v1/companies/"
SOURCE="Employer via SmartRecruiters"
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def posting_url(url,slug,ident=None):
    try:
        u=urlsplit(url)
        m=re.fullmatch(r"/"+re.escape(slug)+r"/(\d+)(?:-[^/]+)?/?",u.path,re.I)
        return bool(u.scheme=="https" and u.hostname=="jobs.smartrecruiters.com"
                    and not u.username and not u.password and u.port in (None,443)
                    and m and (ident is None or m.group(1)==str(ident)))
    except (ValueError,TypeError):
        return False

def valid_index(row,board,now):
    if not isinstance(row,dict):
        return False
    ident=str(row.get("id") or "")
    org=row.get("company") or {}
    loc=row.get("location") or {}
    return bool(re.fullmatch(r"\d+",ident) and str(org.get("identifier","")).casefold()==board["slug"].casefold()
                and str(loc.get("country","")).casefold() in {"in","india"}
                and clean(row.get("name")) and fresh({"posted_at":row.get("releasedDate")},now))

def normalise(row,detail,board,now):
    if not valid_index(row,board,now) or not valid_index(detail,board,now):
        return None
    if (str(row["id"])!=str(detail["id"]) or clean(row["name"]).casefold()!=clean(detail["name"]).casefold()
        or timestamp(row.get("releasedDate"))!=timestamp(detail.get("releasedDate"))
        or detail.get("active") is False):
        return None
    loc=detail["location"]
    if clean((row.get("location") or {}).get("city")).casefold()!=clean(loc.get("city")).casefold():
        return None
    title=clean(detail["name"])
    geo=", ".join(dict.fromkeys(x for x in (clean(loc.get("city")),clean(loc.get("region")),"India") if x))
    link=clean(detail.get("postingUrl"))
    if not posting_url(link,board["slug"],row["id"]):
        return None
    sections=(detail.get("jobAd") or {}).get("sections") or {}
    # Do not use generic company description to infer individual role eligibility.
    raw="\n".join(k+":\n"+str((sections.get(k) or {}).get("text") or "") for k in ("jobDescription","qualifications","additionalInformation"))
    body=clean(html.unescape(re.sub(r"<[^>]+>"," ",raw)))
    if not body or FEE.search(body):
        return None
    department=clean((detail.get("department") or {}).get("label"))+" "+clean((detail.get("function") or {}).get("label"))
    eligibility=classify(title,raw)
    if not eligibility["qualifications"]:
        return None
    posted=timestamp(row["releasedDate"])
    return dict(key="smartrecruiters:"+board["slug"].casefold()+":"+str(row["id"]),
                title=title[:200],company=board["company"],geo=geo[:150],date=posted.date().isoformat(),
                posted_at=posted.isoformat(),date_label="Posted",link=link,source=SOURCE,
                source_board=board["slug"],source_job_id=str(row["id"]),
                qualifications=eligibility["qualifications"],
                eligibility_requirements=eligibility["eligibility_requirements"],eligibility_fingerprint=eligibility["eligibility_fingerprint"],
                ca_required=eligibility["ca_required"],department=department[:150],
                kind=clean((detail.get("typeOfEmployment") or {}).get("label")) or "See listing",
                level=clean((detail.get("experienceLevel") or {}).get("label")) or "See listing",
                remote=loc.get("remote") is True)

def fetch(url,deadline):
    remaining=deadline-time.monotonic()
    if remaining<1:
        raise TimeoutError("source time budget")
    req=Request(url,headers={"Accept":"application/json","User-Agent":"CareerAgent/1.1"})
    with build_opener(NoRedirect()).open(req,timeout=min(8,remaining)) as resp:
        raw=resp.read(4_000_001)
    if len(raw)>4_000_000:
        raise ValueError("response too large")
    return json.loads(raw)

def collect(now,boards,health=None):
    health={} if health is None else health
    found={}
    failed=0
    deadline=time.monotonic()+50
    for board in boards:
        health[board["slug"]]={"status":"deferred"}
    for board in boards:
        if time.monotonic()+3>deadline:
            print("SmartRecruiters: remaining boards deferred by run budget")
            break
        slug=board["slug"]
        checked=0
        try:
            if not re.fullmatch(r"[A-Za-z0-9_-]+",slug):
                raise ValueError("invalid company identifier")
            base=BASE+slug+"/postings"
            offset=0
            candidates=[]
            for _ in range(3):
                query=urlencode({"country":"IN","destination":"PUBLIC","limit":100,"offset":offset,
                     "releasedAfter":(now-dt.timedelta(days=7)).isoformat(timespec="milliseconds")})
                page=fetch(base+"?"+query,deadline)
                rows=page.get("content")
                if not isinstance(rows,list):
                    raise ValueError("invalid list")
                candidates.extend(row for row in rows if valid_index(row,board,now))
                offset+=len(rows)
                if not rows or offset>=int(page.get("totalFound",offset)):
                    break
            # Prefer commerce titles / finance departments but also examine
            # generic business roles for qualification matches.
            candidates.sort(key=lambda x:(bool(commerce_match(clean(x.get("name")))),
                  bool(DEPARTMENT.search(clean((x.get("department") or {}).get("label")))),
                  str(x.get("releasedDate"))),reverse=True)
            # Rotate the detail window, rather than always revisiting top rows.
            if len(candidates)>12:
                start=(int(now.timestamp()//7200)*12)%len(candidates)
                candidates=candidates[start:]+candidates[:start]
            for row in candidates[:12]:
                if time.monotonic()+2>deadline:
                    break
                detail=fetch(base+"/"+str(row["id"]),deadline)
                checked+=1
                j=normalise(row,detail,board,now)
                if j:
                    found[j["key"]]=j
            health[slug]={"status":"partial" if checked<len(candidates) or offset<int(page.get("totalFound",offset)) else "ok","candidates":len(candidates),"checked":checked,"index_rows":offset}
            print(f"SmartRecruiters {slug}: {len(candidates)} fresh public postings; {checked} details checked.")
        except (OSError,ValueError,TypeError,AttributeError,KeyError) as exc:
            health[slug]={"status":"error","error":type(exc).__name__}
            failed+=1
            print(f"SmartRecruiters {slug}: {type(exc).__name__}")
    if boards and failed==len(boards):
        raise RuntimeError("All SmartRecruiters boards failed")
    return list(found.values())
