"""Public HTML discovery for Big Four subsidiary portals.

Only same-host links discovered on approved employer indexes are followed.
No internal JSON endpoints, logins, or requests after an access denial.
Preview only until actual listing extraction is validated.
"""
import datetime as dt
import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin,urlsplit,parse_qs,urlunsplit,urlencode
from urllib.error import HTTPError
from urllib.robotparser import RobotFileParser
from scripts.official_careers import fetch,permitted,UA
from scripts.structured_jobs import extract,extract_microdata,normalise,canonical_url
from scripts.preview_jobs import clean

PORTALS={
 "pwc_india_public":("PwC","https://www.pwc.in/careers/experienced-jobs.html"),
 "pwc_workday_public":("PwC","https://pwc.wd3.myworkdayjobs.com/Global_Experienced_Careers"),
 "ey_early_yello":("EY","https://eyglobal.yello.co/job_boards/c1riT--B2O-KySgYWsZO1Q?locale=en"),
 "pwc_ac":("PwC Acceleration Centres","https://jobs-ta.pwc.com/global/en/search-results"),
 "pwc_sdc":("PwC Acceleration Centres","https://www.pwc.in/careers/sdc-kolkata-jobs.html"),
 "kpmg_india":("KPMG","https://kpmgindia.talentrecruit.com/career-page"),
 "kpmg_kgs_public":("KPMG Global Services","https://ejgk.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3/jobs?location=India&locationId=300000000296042&locationLevel=country&mode=location&sortBy=POSTING_DATES_DESC"),
 "kpmg_kdn_public":("KPMG Delivery Network India","https://ejgk.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3001/jobs?location=India&locationId=300000000296042&locationLevel=country&mode=location&sortBy=POSTING_DATES_DESC"),
 "deloitte_usi":("Deloitte US-India Offices","https://usijobs.deloitte.com/careersusi"),
}
SOURCE="Official public careers preview"

class Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links=[]
        self.anchor=None
    def handle_starttag(self,tag,attrs):
        if tag=="a":
            self.anchor=[dict(attrs).get("href",""),[]]
    def handle_data(self,data):
        if self.anchor:
            self.anchor[1].append(data)
    def handle_endtag(self,tag):
        if tag=="a" and self.anchor:
            self.links.append((self.anchor[0],clean(" ".join(self.anchor[1]))))
            self.anchor=None

def listing_link(portal,href):
    _,index=PORTALS[portal]
    host=urlsplit(index).hostname
    link=canonical_url(urljoin(index,href),{host})
    if not link:
        return ""
    u=urlsplit(link)
    if portal in {"pwc_india_public","pwc_sdc"}:
        q=parse_qs(u.query)
        paths={urlsplit(index).path}
        if portal=="pwc_india_public":
            paths.update({"/careers/experienced-jobs/description.html","/in/en/careers/experienced-jobs/description.html"})
        elif portal=="pwc_sdc":
            paths.add("/careers/sdc-kolkata-jobs/description.html")
        if u.path not in paths or len(q.get("wdjobreqid",[]))!=1 or not re.fullmatch(r"[A-Za-z0-9_-]+",q.get("wdjobreqid",[""])[0]):
            return ""
        # Preserve the real detail-selection query parameters.
        return link
    if portal.startswith("kpmg_") and portal!="kpmg_india":
        prefix=urlsplit(index).path.rstrip("/").removesuffix("/jobs")+"/job/"
        return link if re.fullmatch(re.escape(prefix)+r"\d+/?",u.path) else ""
    if portal=="deloitte_usi":
        return link if re.fullmatch(r"/careersusi/JobDetail/[^/]+/\d+/?",u.path,re.I) else ""
    if portal=="pwc_ac":
        return link if re.fullmatch(r"/global/en/job/[^/]+(?:/[^/]+)?/?",u.path,re.I) else ""
    if portal=="ey_early_yello":
        return link if (re.fullmatch(r"/jobs/[A-Za-z0-9_-]+/?",u.path) and
               parse_qs(u.query)=={"job_board_id":["c1riT--B2O-KySgYWsZO1Q"]}) else ""
    if portal=="pwc_workday_public":
        return link if (not u.query and re.fullmatch(
            r"/(?:en-US/)?Global_Experienced_Careers/job/(?:[^/?]+/)*[^/?]+_(?:[0-9]+WD|DB_[0-9]+)(?:-[0-9]+)?/?",
            u.path,re.I)) else ""
    # TalentRecruit: conservative job-detail paths, never application forms.
    return link if re.search(r"/(?:job-detail|job-details|job)/[^/?]+",u.path,re.I) else ""

class TableRows(HTMLParser):
    """Pair a publicly rendered first-cell job title with links in its row."""
    def __init__(self):
        super().__init__()
        self.rows=[]
        self.row=None
        self.cell=None
    def handle_starttag(self,tag,attrs):
        if tag=="tr":
            self.row=[[],[]]
        elif self.row is not None and tag=="td":
            self.cell=[]
        elif self.row is not None and tag=="a":
            self.row[1].append(dict(attrs).get("href",""))
    def handle_data(self,data):
        if self.cell is not None:
            self.cell.append(data)
    def handle_endtag(self,tag):
        if tag=="td" and self.row is not None and self.cell is not None:
            self.row[0].append(clean(" ".join(self.cell)))
            self.cell=None
        elif tag=="tr" and self.row is not None:
            self.rows.append(self.row)
            self.row=None
            self.cell=None

def index_links(portal,markup):
    p=Anchors()
    p.feed(markup)
    found={}
    for href,title in p.links:
        link=listing_link(portal,href)
        if link and title:
            found[link]=title
    if portal in {"pwc_india_public","pwc_sdc"}:
        rows=TableRows()
        rows.feed(markup)
        for cells,hrefs in rows.rows:
            if not cells or not cells[0]:
                continue
            for href in hrefs:
                link=listing_link(portal,href)
                if link:
                    found[link]=cells[0]
    return found

def requisition_id(portal,link):
    """Canonical employer requisition, including equivalent PwC AC URL forms."""
    if not listing_link(portal,link):
        return ""
    u=urlsplit(link)
    if portal in {"pwc_india_public","pwc_sdc"}:
        return parse_qs(u.query).get("wdjobreqid",[""])[0].upper()
    if portal=="pwc_ac":
        token=u.path.split("/")[4]
        m=re.fullmatch(r"(?:PACPACGLOBAL)?(\d+WD)(?:EXTERNALENGLOBAL)?",token,re.I)
        return m.group(1).upper() if m else ""
    if portal=="pwc_workday_public":
        m=re.search(r"_([0-9]+WD|DB_[0-9]+)(?:-([0-9]+))?/?$",u.path,re.I)
        return (m.group(1)+("-"+m.group(2) if m.group(2) else "")).upper() if m else ""
    return u.path.rstrip("/").rsplit("/",1)[-1]

def normalise_detail(portal,link,title,markup,now):
    company,index=PORTALS[portal]
    if listing_link(portal,link)!=link:
        return None
    ident=requisition_id(portal,link)
    if not ident:
        return None
    host=urlsplit(index).hostname
    brand="Deloitte" if portal=="deloitte_usi" else "KPMG" if portal.startswith("kpmg_") else "EY" if portal=="ey_early_yello" else "PwC"
    for row in extract(markup) or extract_microdata(markup,link,brand):
        # Require exact employer-owned requisition identity, not identical
        # tracking parameters or presentation slugs.
        row_url=canonical_url(urljoin(link,str(row.get("url") or link)),{host})
        if requisition_id(portal,row_url)!=ident:
            continue
        org=row.get("hiringOrganization") or {}
        name=clean(org.get("name")) if isinstance(org,dict) else ""
        # Phenom's public PwC AC JobPosting can omit the name inside
        # hiringOrganization. The exact employer-owned hostname and matching
        # live index/detail requisition establish provenance; do not override
        # a contradictory explicit organization. No other portal gets this
        # exception, and date / qualifications / India remain mandatory.
        if portal=="pwc_ac" and isinstance(org,dict) and org and not name:
            alternatives=[clean(org.get(k)) for k in ("Name","legalName","alternateName") if isinstance(org.get(k),str) and clean(org.get(k))]
            if alternatives and any(not re.search(r"\bPwC\b|PricewaterhouseCoopers",n,re.I) for n in alternatives):
                continue
            row=dict(row,hiringOrganization=dict(org,name="PwC"))
        elif brand=="PwC" and re.fullmatch(r"PricewaterhouseCoopers(?: (?:LLP|Private Limited|Acceleration Centers|Acceleration Centres))?",name,re.I):
            row=dict(row,hiringOrganization=dict(org,name="PwC"))
        job=normalise(dict(row,url=link),link,brand,{host},now,SOURCE)
        if not job or clean(job["title"]).casefold()!=clean(title).casefold():
            continue
        job["company"]=company
        job["source_board"]=portal
        job["source_job_id"]=ident
        job["key"]="public_big4:"+portal+":"+ident
        return job
    return None

def collect_one(portal,now,limit=3,seconds=25):
    company,index=PORTALS[portal]
    host=urlsplit(index).hostname
    deadline=time.monotonic()+seconds
    report={"portal":portal,"status":"not_checked","candidates":0,"details":0,"jobs":[]}
    try:
        try:
            rules=fetch("https://"+host+"/robots.txt",host,deadline)
        except HTTPError as e:
            # A missing robots file is not a bot block (RFC 9309). For these
            # explicitly linked public HTML pages only, allow a bounded probe.
            # Do not use this exception for internal APIs.
            if e.code!=404:
                raise
            rules="User-agent: *\nDisallow:"
            report["robots"]="404_not_present"
        else:
            if not re.search(r"(?im)^\s*user-agent\s*:",rules):
                raise RuntimeError("unrecognized robots response")
            report["robots"]="present"
        if not permitted(rules,index):
            report["status"]="robots_disallowed"
            return report
        rp=RobotFileParser()
        rp.parse(rules.splitlines())
        delay=max(2,rp.crawl_delay(UA) or rp.crawl_delay("*") or 0)
        time.sleep(delay)
        markup=fetch(index,host,deadline)
        candidates=index_links(portal,markup)
        report.update(status="index_read",candidates=len(candidates),html_bytes=len(markup),structured_nodes=len(extract(markup)))
        for link,title in list(candidates.items())[:limit]:
            if time.monotonic()+delay+2>=deadline:
                break
            if not permitted(rules,link):
                continue
            time.sleep(delay)
            detail=fetch(link,host,deadline)
            report["details"]+=1
            job=normalise_detail(portal,link,title,detail,now)
            if job:
                report["jobs"].append(job)
        report["status"]="validated" if report["jobs"] else "no_verified_vacancy"
    except (OSError,ValueError,RuntimeError,TypeError) as e:
        report.update(status="access_or_schema_error",error=type(e).__name__,http=getattr(e,"code",None))
    return report

def collect(now,boards):
    result=[]
    for board in boards:
        if not board.get("enabled") or board["id"] not in PORTALS:
            continue
        report=collect_one(board["id"],now)
        print("PUBLIC_BIG4",json.dumps({k:v for k,v in report.items() if k!="jobs"}), "matches",len(report["jobs"]))
        result.extend(report["jobs"])
    return result
