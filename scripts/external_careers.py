"""Bounded, read-only external career-site adapters for Workday and Oracle.

Preview-first; source registry must explicitly approve production. Never
derive dates from relative listing age, bypass robots or follow redirects.
"""
import datetime as dt
import json
import re
import time
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,build_opener
from scripts.official_careers import NoRedirect,permitted,UA
from scripts.structured_jobs import canonical_url
from scripts.delivery_rules import fresh
from scripts.employer_qualifications import classify
from scripts.preview_jobs import clean,timestamp
from scripts.lever_jobs import INDIA
from scripts.youth4work import FEE

BOARDS={
    "pwc_india":("PwC","pwc.wd3.myworkdayjobs.com","Global_Experienced_Careers","workday"),
    "kpmg_kgs":("KPMG Global Services","ejgk.fa.em2.oraclecloud.com","CX_3","oracle"),
    "kpmg_kdn":("KPMG Delivery Network India","ejgk.fa.em2.oraclecloud.com","CX_3001","oracle"),
}
SOURCE="Employer via external careers"

def root(board):
    _,host,site,kind=BOARDS[board]
    return "https://"+host,site,kind

def public_link(board,path):
    base,site,kind=root(board)
    if kind=="workday" and re.fullmatch(r"/job/(?:[^/?#]+/)*[^/?#]+",path):
        return base+"/"+site+path
    if kind=="oracle" and re.fullmatch(r"[0-9]+",path):
        return base+"/hcmUI/CandidateExperience/en/sites/"+site+"/job/"+path
    return ""

def approved_link(board,link):
    if board not in BOARDS:
        return False
    base,site,kind=root(board)
    if not canonical_url(link,{urlsplit(base).hostname}):
        return False
    p=urlsplit(link)
    prefix="/"+site if kind=="workday" else "/hcmUI/CandidateExperience/en/sites/"+site+"/job/"
    if not p.path.startswith(prefix) or p.query or p.fragment:
        return False
    return public_link(board,p.path[len(prefix):])==link

def job(board,ident,title,geo,date,expiry,description,link,now,kind="See employer listing"):
    if not title or not ident or not geo or not INDIA.search(geo) or not approved_link(board,link):
        return None
    if not timestamp(date) or (expiry and not timestamp(expiry)) or not fresh({"posted_at":date,"expires_at":expiry},now):
        return None
    if FEE.search(str(description)):
        return None
    eligibility=classify(title,description)
    if not eligibility["qualifications"]:
        return None
    return dict(key=board+":"+str(ident),source_job_id=str(ident),source_board=board,
                source=SOURCE,company=BOARDS[board][0],title=title[:200],geo=geo[:150],
                date=timestamp(date).date().isoformat(),posted_at=date,date_label="Posted",
                expires_at=expiry,link=link,kind=kind or "See employer listing",
                level="See employer listing",remote=False,**eligibility)

def workday_normalise(board,row,detail,now):
    data=detail.get("jobPostingInfo") or {}
    path=row.get("externalPath") or ""
    title=clean(data.get("title"))
    geo=clean(data.get("location"))
    country=((data.get("jobRequisitionLocation") or {}).get("country") or {}).get("alpha2Code")
    if title.casefold()!=clean(row.get("title")).casefold() or (country and str(country).upper()!="IN"):
        return None
    if country and not INDIA.search(geo):
        geo+=", India"
    if not geo:
        geo=clean(row.get("locationsText"))
    if not INDIA.search(geo):
        return None
    ident=clean(data.get("jobReqId"))
    if not ident or not path.casefold().endswith("_"+ident.casefold()):
        return None
    return job(board,ident,title,geo,data.get("startDate"),data.get("endDate"),
               data.get("jobDescription"),public_link(board,path),now,clean(data.get("timeType")))

def oracle_rows(data):
    items=data.get("items")
    if not isinstance(items,list):
        raise ValueError("unknown Oracle list response")
    rows=[]
    for item in items:
        if isinstance(item.get("requisitionList"),list):
            rows.extend(item["requisitionList"])
        elif item.get("Id"):
            rows.append(item)
    return rows

def oracle_normalise(board,row,detail,now):
    items=detail.get("items") or []
    if len(items)!=1:
        return None
    d=items[0]
    ident=clean(row.get("Id"))
    title=clean(d.get("Title"))
    geo=clean(d.get("PrimaryLocation") or row.get("PrimaryLocation"))
    if not ident or clean(d.get("Id"))!=ident or title.casefold()!=clean(row.get("Title")).casefold():
        return None
    posted=d.get("ExternalPostedStartDate") or d.get("PostingStartDate")
    indexed=row.get("PostedDate") or row.get("ExternalPostedStartDate") or row.get("PostingStartDate")
    if not timestamp(posted) or not timestamp(indexed) or timestamp(posted).date()!=timestamp(indexed).date():
        return None
    desc="\n".join(str(d.get(k) or "") for k in ("ExternalDescriptionStr","ExternalResponsibilitiesStr"))+"\nQualifications:\n"+str(d.get("ExternalQualificationsStr") or "")
    return job(board,ident,title,geo,posted,d.get("ExternalPostedEndDate"),desc,public_link(board,ident),now)

class Reader:
    def __init__(self,board,seconds=35):
        self.base,self.site,self.kind=root(board)
        self.deadline=time.monotonic()+seconds
        self.last=0
        self.delay=1.5
        self.rules=self.request(self.base+"/robots.txt",robots=True)
        if not re.search(r"(?im)^\s*user-agent\s*:",self.rules):
            raise RuntimeError("robots unavailable")
        from urllib.robotparser import RobotFileParser
        rp=RobotFileParser()
        rp.parse(self.rules.splitlines())
        self.delay=max(1.5,rp.crawl_delay(UA) or rp.crawl_delay("*") or 0)
    def request(self,url,payload=None,robots=False):
        if not canonical_url(url,{urlsplit(self.base).hostname}):
            raise ValueError("host not allowed")
        if not robots and not permitted(self.rules,url):
            raise PermissionError("robots disallowed")
        delay=max(0,self.delay-(time.monotonic()-self.last))
        if time.monotonic()+delay+2>self.deadline:
            raise TimeoutError("source budget")
        time.sleep(delay)
        headers={"User-Agent":UA+"/1.2","Accept":"text/plain" if robots else "application/json"}
        data=None
        if payload is not None:
            headers["Content-Type"]="application/json"
            data=json.dumps(payload).encode()
        req=Request(url,headers=headers,data=data)
        with build_opener(NoRedirect()).open(req,timeout=min(8,self.deadline-time.monotonic())) as resp:
            raw=resp.read(3_000_001)
        self.last=time.monotonic()
        if len(raw)>3_000_000:
            raise ValueError("response too large")
        return raw.decode("utf-8",errors="replace") if robots else json.loads(raw)

def collect_one(board,now,reader=None):
    reader=reader or Reader(board)
    base,site,kind=root(board)
    found=[]
    if kind=="workday":
        api=base+"/wday/cxs/pwc/"+site
        # Search location, not role title; final classification uses full details.
        page=reader.request(api+"/jobs",{"appliedFacets":{},"limit":20,"offset":(int(now.timestamp()//7200)%4)*20,"searchText":"India"})
        rows=page.get("jobPostings")
        if not isinstance(rows,list):
            raise ValueError("unknown Workday list")
        candidates=[r for r in rows if INDIA.search(clean(r.get("locationsText"))) and public_link(board,r.get("externalPath",""))]
        print(board,"list rows",len(rows),"India candidates",len(candidates),"sample keys",sorted(rows[0]) if rows else [])
        for row in candidates[:6]:
            try:
                detail=reader.request(api+row["externalPath"])
                print(board,"detail fields",sorted((detail.get("jobPostingInfo") or {}).keys()))
                item=workday_normalise(board,row,detail,now)
                if item:
                    found.append(item)
            except TimeoutError:
                break
    else:
        api=base+"/hcmRestApi/resources/latest/"
        query=urlencode({"onlyData":"true","expand":"requisitionList","finder":f"findReqs;siteNumber={site},limit=20,offset={(int(now.timestamp()//7200)%4)*20},sortBy=POSTING_DATES_DESC"})
        rows=oracle_rows(reader.request(api+"recruitingCEJobRequisitions?"+query))
        candidates=[r for r in rows if INDIA.search(clean(r.get("PrimaryLocation"))) and public_link(board,clean(r.get("Id")))]
        print(board,"list rows",len(rows),"India candidates",len(candidates),"sample keys",sorted(rows[0]) if rows else [])
        for row in candidates[:6]:
            try:
                q=urlencode({"onlyData":"true","finder":f"ById;Id={row['Id']},siteNumber={site}"})
                detail=reader.request(api+"recruitingCEJobRequisitionDetails?"+q)
                print(board,"detail fields",sorted((detail.get("items") or [{}])[0]))
                item=oracle_normalise(board,row,detail,now)
                if item:
                    found.append(item)
            except TimeoutError:
                break
    return found

def collect(now,boards):
    found={}
    for b in boards:
        ident=b["id"]
        if b.get("enabled") is False:
            print(ident,"paused:",b.get("collection_status","disabled"))
            continue
        if ident not in BOARDS:
            continue
        try:
            rows=collect_one(ident,now)
            for row in rows:
                found[row["key"]]=row
            print(ident,"qualification matches",len(rows))
        except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
            print(ident,"collection stopped:",type(exc).__name__,getattr(exc,"code",""),str(exc)[:160] if isinstance(exc,PermissionError) else "")
    return list(found.values())
