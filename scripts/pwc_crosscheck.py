"""PwC India -> employer-linked Workday public detail verification.

Only directly observed public Apply links are used. No application form is
visited, no login, no internal endpoint replay, no alternate access after a
restriction. The paired collector remains diagnostic until a live sample is
reviewed and the source is explicitly approved.
"""
import datetime as dt
import re
import time
from urllib.parse import parse_qs, urlsplit, urlunsplit, urljoin
from urllib.error import HTTPError
from urllib.robotparser import RobotFileParser
from scripts.delivery_rules import fresh, IST
from scripts.official_careers import fetch, permitted, UA
from scripts.preview_jobs import clean, timestamp
from scripts.public_big4 import listing_link, requisition_id
from scripts.structured_jobs import canonical_url, extract, normalise

INDIA="pwc_india_public"
WORKDAY="pwc_workday_public"
INDIA_HOST="www.pwc.in"
WORKDAY_HOST="pwc.wd3.myworkdayjobs.com"
SOURCE="PwC cross-verified public careers preview"
BLOCK_CODES={401,403,429}
CLOSED=re.compile(r"(?im)^\s*(?:this (?:job|position|posting) (?:is no longer available|has expired|is closed|is not available)|applications (?:are )?closed|job not found)\b")
APPLY=re.compile(r"^apply(?: now| for this job)?$",re.I)
PWC=re.compile(r"(?i)^(?:PwC|PricewaterhouseCoopers)(?: India| LLP| Private Limited| Services LLP| [Ii]ndia LLP)?$")


def title_key(value):
    return re.sub(r"[\W_]+"," ",clean(value).casefold()).strip()


def title_present(title,text):
    k=title_key(title)
    return bool(k and k in {title_key(line) for line in text.splitlines()})


def india_requisition(link):
    """Require the employer's actual Indian experienced job-detail selector."""
    try:
        if listing_link(INDIA,link)!=link:
            return ""
        q=parse_qs(urlsplit(link).query)
        if [x.upper() for x in q.get("wdcountry",[])]!=["IND"]:
            return ""
        if q.get("wdjobsite") and [x.casefold() for x in q["wdjobsite"]]!=["global_experienced_careers"]:
            return ""
        return requisition_id(INDIA,link)
    except (ValueError,TypeError):
        return ""


def workday_detail(india_link,visible_apply_hrefs):
    """The only derived URL is the public detail behind the direct Apply link.

    Remove exactly the trailing /apply segment. Preserve the posting version:
    do not strip a requisition suffix or synthesize a slug from a search hit.
    """
    ident=india_requisition(india_link)
    if not ident:
        return ""
    matches=set()
    for raw in visible_apply_hrefs:
        try:
            absolute=urljoin(india_link,raw)
            p=urlsplit(absolute)
            if p.query or p.fragment or not canonical_url(absolute,{WORKDAY_HOST}):
                continue
            if not p.path.endswith("/apply") and not p.path.endswith("/apply/"):
                continue
            path=p.path.rstrip("/").removesuffix("/apply")
            candidate=urlunsplit(("https",WORKDAY_HOST,path,"",""))
            if listing_link(WORKDAY,candidate)==candidate and requisition_id(WORKDAY,candidate)==ident:
                matches.add(candidate)
        except (TypeError,ValueError):
            continue
    return next(iter(matches)) if len(matches)==1 else ""


def explicit_date(raw):
    from scripts.browser_big4 import exact_date
    if isinstance(raw,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T.*)?",raw.strip()) and timestamp(raw):
        return raw.strip()
    return exact_date(raw) if isinstance(raw,str) else ""


def identifiers(row):
    obj=row.get("identifier")
    if isinstance(obj,dict):
        obj=obj.get("value")
    values=[obj,row.get("jobReqId"),row.get("requisitionId")]
    return {clean(x).upper() for x in values if isinstance(x,str) and clean(x)}


def same_days(values):
    return {timestamp(x).date().isoformat() for x in values if timestamp(x)}


def verify_pair(india_link,index_title,india_markup,india_text,apply_hrefs,
                workday_url,workday_markup,workday_text,workday_apply,now):
    """Return (reason, normalized vacancy or None). Only live exact pairs qualify."""
    from scripts.browser_big4 import labelled,text_detail
    ident=india_requisition(india_link)
    if not ident or workday_detail(india_link,apply_hrefs)!=workday_url:
        return "unmatched_apply_link",None
    if not title_present(index_title,india_text) or not title_present(index_title,workday_text):
        return "title_mismatch",None
    if not workday_apply or CLOSED.search(india_text) or CLOSED.search(workday_text):
        return "not_open",None
    visible_ids={x.upper() for x in labelled(workday_text,("Job Requisition ID","Requisition ID","Job ID"))}
    if visible_ids and visible_ids!={ident}:
        return "requisition_mismatch",None
    rows=[row for row in extract(workday_markup) if title_key(row.get("title"))==title_key(index_title)]
    if len(rows)>1:
        return "ambiguous_structured_posting",None
    row=rows[0] if rows else {}
    explicit_ids=identifiers(row)
    if explicit_ids and explicit_ids!={ident}:
        return "requisition_mismatch",None
    if not visible_ids and not explicit_ids:
        return "missing_explicit_requisition",None
    if row.get("url"):
        u=canonical_url(urljoin(workday_url,str(row["url"])),{WORKDAY_HOST})
        if not u or requisition_id(WORKDAY,u)!=ident:
            return "requisition_mismatch",None
    if row:
        org=row.get("hiringOrganization")
        if not isinstance(org,dict) or not PWC.fullmatch(clean(org.get("name"))):
            return "employer_mismatch",None
        if row.get("active") is False or str(row.get("status","open")).casefold() not in {"open","active","published"}:
            return "not_open",None
    labels=("Posting Date","Date Posted","Posted Date","Job Posting Date","Posted on")
    dates=[]
    if row.get("datePosted"):
        d=explicit_date(row["datePosted"])
        if not d:
            return "invalid_original_date",None
        dates.append(d)
    dates.extend(d for x in labelled(workday_text,labels) if (d:=explicit_date(x)))
    if not dates:
        return "missing_original_date",None
    if len(same_days(dates))!=1 or not all(fresh({"posted_at":d},now) for d in dates):
        return "stale_or_conflicting_date",None
    india_dates=[d for x in labelled(india_text,labels) if (d:=explicit_date(x))]
    for candidate in extract(india_markup):
        if title_key(candidate.get("title"))!=title_key(index_title):
            continue
        if identifiers(candidate) and identifiers(candidate)!={ident}:
            return "requisition_mismatch",None
        if candidate.get("active") is False or str(candidate.get("status","open")).casefold() not in {"open","active","published"}:
            return "not_open",None
        if candidate.get("validThrough"):
            end=explicit_date(candidate["validThrough"])
            if not end:
                return "unverified_expiry",None
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}",end):
                end=dt.datetime.fromisoformat(end).replace(tzinfo=IST).isoformat()
            if not fresh({"posted_at":dates[0],"expires_at":end},now):
                return "expired",None
        if candidate.get("datePosted"):
            d=explicit_date(candidate["datePosted"])
            if not d:
                return "invalid_india_date",None
            india_dates.append(d)
    if india_dates and same_days(india_dates)!=same_days(dates):
        return "conflicting_india_date",None
    # If visible expiry is relative or malformed, withhold rather than ignore.
    expiry_labels=labelled(workday_text,("End Date","Apply Before","Application Deadline","Closing Date"))
    expiry_dates=[explicit_date(re.sub(r"\s*\(\d+ days? left to apply\)\s*$","",x,flags=re.I)) for x in expiry_labels]
    if any(not x for x in expiry_dates) or len(same_days(expiry_dates))>1:
        return "unverified_expiry",None
    expiry=row.get("validThrough")
    if expiry:
        expiry=explicit_date(expiry)
        if not expiry or expiry_dates and same_days([expiry])!=same_days(expiry_dates):
            return "unverified_expiry",None
    elif expiry_dates:
        expiry=expiry_dates[0]
    if expiry and re.fullmatch(r"\d{4}-\d{2}-\d{2}",expiry):
        expiry=dt.datetime.fromisoformat(expiry).replace(tzinfo=IST).isoformat()
    if expiry and not fresh({"posted_at":dates[0],"expires_at":expiry},now):
        return "expired",None
    if row:
        # Structured posting supplies explicit India location and actual
        # qualification evidence. Do not fill missing country from the URL.
        job=normalise(dict(row,title=index_title,url=india_link,
                           hiringOrganization={"name":"PwC"},datePosted=dates[0],validThrough=expiry),
                      india_link,"PwC",{INDIA_HOST},now,SOURCE)
    else:
        # The visible-text fallback must independently provide absolute date,
        # explicit India location, qualifications and active application action.
        job=text_detail(WORKDAY,workday_url,index_title,workday_text,now)
        if job:
            job.update(link=india_link,source=SOURCE,expires_at=expiry)
    if not job:
        return "unverified_location_or_eligibility",None
    job.update(source_board=INDIA,source_job_id=ident,key="public_big4:"+INDIA+":"+ident,
               verified_workday_url=workday_url,date_evidence="workday_original_posting_date")
    return "verified",job


class WorkdayRestricted(RuntimeError):
    pass


class WorkdayReader:
    """Isolated public browser context with independent robots/host checks."""
    def __init__(self,browser,deadline):
        from scripts.browser_big4 import CHALLENGE
        self.deadline=deadline
        self.context=None
        self.blocked=[]
        self.challenge=CHALLENGE
        try:
            self.rules=fetch("https://"+WORKDAY_HOST+"/robots.txt",WORKDAY_HOST,deadline)
        except HTTPError as exc:
            if exc.code!=404:
                raise WorkdayRestricted("robots_http_"+str(exc.code)) from exc
            self.rules="User-agent: *\nDisallow:"
        if not re.search(r"(?im)^\s*user-agent\s*:",self.rules):
            raise WorkdayRestricted("robots_unavailable")
        rp=RobotFileParser();rp.parse(self.rules.splitlines())
        self.delay=max(2,rp.crawl_delay(UA) or rp.crawl_delay("*") or 0)
        self.context=browser.new_context(user_agent=UA+"/1.3")
        try:
            self.page=self.context.new_page()
            self.page.route("**/*",self.guard)
            self.page.on("response",self.response)
        except Exception:
            self.close()
            raise

    def close(self):
        if self.context:
            self.context.close()
            self.context=None

    def allowed(self,url):
        return bool(listing_link(WORKDAY,url)==url and permitted(self.rules,url))

    def guard(self,route):
        req=route.request
        if req.is_navigation_request() and req.frame==self.page.main_frame and not self.allowed(req.url):
            self.blocked.append("navigation_not_permitted")
            route.abort()
        else:
            route.continue_()

    def response(self,response):
        if urlsplit(response.url).hostname==WORKDAY_HOST and response.status in BLOCK_CODES:
            self.blocked.append("HTTP_"+str(response.status))

    def read(self,url):
        if self.blocked or not self.allowed(url):
            raise WorkdayRestricted("robots_or_navigation_disallowed")
        if time.monotonic()+self.delay+3>=self.deadline:
            raise TimeoutError("paired source budget reached")
        time.sleep(self.delay)
        try:
            resp=self.page.goto(url,wait_until="domcontentloaded",
                               timeout=min(15000,int((self.deadline-time.monotonic())*1000)))
        except Exception as exc:
            if self.blocked:
                raise WorkdayRestricted(self.blocked[0]) from exc
            raise
        if self.blocked:
            raise WorkdayRestricted(self.blocked[0])
        if not resp or resp.status>=400:
            raise WorkdayRestricted("workday_http_"+str(resp.status if resp else "unknown"))
        if not self.allowed(self.page.url) or requisition_id(WORKDAY,self.page.url)!=requisition_id(WORKDAY,url):
            raise WorkdayRestricted("redirect_identity_or_policy")
        # Bounded wait for the actual visible Apply action. No clicking.
        for _ in range(10):
            if self.blocked or time.monotonic()+2>=self.deadline:
                break
            if self.page.get_by_text(APPLY,exact=True).count():
                break
            self.page.wait_for_timeout(650)
        if self.blocked or self.challenge.search(clean(self.page.title())):
            raise WorkdayRestricted(self.blocked[0] if self.blocked else "access_challenge")
        visible=self.page.locator("body").inner_text(timeout=3000)
        apply=any(el.is_visible() for el in self.page.get_by_text(APPLY,exact=True).all())
        return self.page.content(),visible,apply
