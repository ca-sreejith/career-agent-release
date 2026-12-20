"""Bounded ten-employer pilot. No credentialed requests or posting on job boards.

Only official, reviewed public indexes and current detail pages are read.
No guessed posting dates, hidden APIs, CAPTCHA solving, proxying or counting
an index without recognizable records as healthy. Pilot data stay private.
"""
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import re
import time
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from scripts.browser_big4 import BLOCK_CODES, CHALLENGE, exact_date, labelled
from scripts.delivery_rules import fresh, IST
from scripts.official_careers import UA, fetch, permitted
from scripts.preview_jobs import clean, timestamp
from scripts.structured_jobs import canonical_url, extract, normalise

PATH = Path("expansion-current.json")
SOURCE = "Official expansion careers"
IDS = frozenset(("bdo_india", "grant_thornton_bharat", "forvis_mazars_india",
                 "rsm_india", "nexdigm", "nangia_nxt", "exl_india",
                 "genpact_india", "jpmorgan_india", "goldman_sachs_india"))
APPLY = re.compile(r"^(?:apply(?: now)?(?: for (?:this job|this position|.+))?|start application)$", re.I)
REPAIRED = frozenset(("goldman_sachs_india","genpact_india","rsm_india","forvis_mazars_india"))
REVISION = 2
INDIA_CITIES = re.compile(r"\b(?:Bengaluru|Bangalore|Gurugram|Gurgaon|Hyderabad|Kolkata|Mumbai|Pune|Chennai|Noida|Delhi|Jaipur|Ahmedabad|Kochi|Coimbatore|Chandigarh)\b",re.I)
WORKDAY_HOSTS = {"genpact.wd108.myworkdayjobs.com","rsm.wd1.myworkdayjobs.com"}
PAIR_HOSTS = {"hdpc.fa.us2.oraclecloud.com","rsm.wd1.myworkdayjobs.com"}

CLOSED = re.compile(r"\b(?:this (?:job|position) (?:is no longer available|has expired|is closed)|applications (?:are )?closed|job not found)\b", re.I)
PRIORITY = re.compile(r"\b(?:audit|account\w*|finance|financial|tax|assurance|treasury|transfer pricing|valuation|compliance|risk|payroll|credit|banking|controller|articleship|trainee)\b", re.I)
DATE_LABELS = ("Posting Date", "Date Posted", "Posted Date", "Job Posting Date", "Posted on", "Published")
LOCATION_LABELS = ("Location", "Locations", "Job Location", "Primary Location", "Country/Region", "Location City")


def boards(cfg):
    return {b["id"]: b for b in cfg.get("expansion_employers", [])
            if b.get("id") in IDS and b.get("enabled") is True
            and b.get("official_careers_evidence", "").startswith("https://")}


def detail_url(portal, raw):
    try:
        host = urlsplit(portal["index"]).hostname
        link = canonical_url(urljoin(portal["index"], raw), {host})
        u = urlsplit(link)
        # Tracking parameters must not change posting identity. Only Nexdigm's
        # explicitly registered id query is necessary to locate a vacancy.
        if "career-details" in u.path:
            target = u.path + ("?" + u.query if u.query else "")
        else:
            target = u.path
            link = link.split("?", 1)[0]
        return link if link and re.fullmatch(portal["detail_pattern"], target) else ""
    except (TypeError, ValueError, KeyError):
        return ""


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = []
        self.current = None
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.current = (dict(attrs).get("href") or "", [])
    def handle_data(self, data):
        if self.current:
            self.current[1].append(data)
    def handle_endtag(self, tag):
        if tag == "a" and self.current:
            self.anchors.append((self.current[0], clean(" ".join(self.current[1]))))
            self.current = None


def candidates(portal, markup):
    parser = Links()
    parser.feed(markup)
    result = {}
    for raw, title in parser.anchors:
        link = detail_url(portal, raw)
        if link and title and not APPLY.fullmatch(title):
            # A descriptive index anchor is needed for identity matching.
            result.setdefault(link, title)
    return result


def title_key(value):
    return " ".join(re.findall(r"[\w]+",clean(value).casefold()))


def title_agrees(index, heading):
    a,b=title_key(index),title_key(heading)
    return bool(b and (a==b or len(b.split())>=2 and f" {b} " in f" {a} "))


def match_heading(index, headings, visible):
    # Prefer an actual rendered job heading; only fall back to an exact line.
    matches={clean(h) for h in headings if title_agrees(index,h)}
    if len(matches)==1:
        return next(iter(matches))
    if not matches and title_key(index) in {title_key(x) for x in visible.splitlines()}:
        return clean(index)
    return ""


def requisition(link):
    u=urlsplit(link)
    if u.hostname=="higher.gs.com":
        m=re.fullmatch(r"/roles/(\d+)/?",u.path)
    elif u.hostname=="hdpc.fa.us2.oraclecloud.com":
        m=re.fullmatch(r"/hcmUI/CandidateExperience/en/sites/(?:LateralHiring|CX_3002)/job/(\d+)/?",u.path)
    elif u.hostname=="jobs.rsmus.com":
        m=re.fullmatch(r"/posting/[^/]+/(JR\d+)/?",u.path,re.I)
    elif u.hostname in WORKDAY_HOSTS:
        m=re.search(r"_(JR\d+|R\d+)(?:-\d+)?/?$",u.path,re.I)
    else:
        m=None
    return m.group(1).upper() if m else ""


def same_listing(portal, expected, actual):
    actual=detail_url(portal,actual)
    return bool(actual and (actual.rstrip("/")==expected.rstrip("/") or
                urlsplit(actual).hostname in WORKDAY_HOSTS and requisition(actual)
                and requisition(actual)==requisition(expected)))


def public_pair(board, link, hrefs):
    """Use only a visible employer-provided Apply link; never visit the form."""
    ident=requisition(link)
    if not ident:
        return ""
    targets=set()
    for raw in hrefs:
        u=urlsplit(urljoin(link,raw))
        safe=canonical_url(u.geturl(),PAIR_HOSTS)
        if not safe:
            continue
        if board["id"]=="goldman_sachs_india" and u.hostname=="hdpc.fa.us2.oraclecloud.com":
            path=re.fullmatch(r"(/hcmUI/CandidateExperience/en/sites/(?:LateralHiring|CX_3002)/job/\d+)/apply(?:/email)?/?",u.path)
        elif board["id"]=="rsm_india" and u.hostname=="rsm.wd1.myworkdayjobs.com":
            path=re.fullmatch(r"(/(?:[a-z]{2}-[A-Z]{2}/)?RSMCareers/job/[^?#]+_JR\d+(?:-\d+)?)/apply/?",u.path,re.I)
        else:
            continue
        if path:
            target="https://"+u.hostname+path.group(1)
            if requisition(target)==ident:
                targets.add(target)
    return next(iter(targets)) if len(targets)==1 else ""


def job_key(board, link):
    identity=(requisition(link) or link.rstrip("/")) if board["id"] in REPAIRED else link
    return "expansion:" + board["id"] + ":" + hashlib.sha256(identity.encode()).hexdigest()[:32]


def workday_bound(value, now):
    # Provider labels can be rounded/calendar-day based in another time zone.
    # Use a conservative full-day plus 24-hour margin, not an invented date.
    m=re.fullmatch(r"Posted (Today|Yesterday|([0-9]+) Days? Ago)",clean(value),re.I)
    if not m:
        return None
    n=0 if m[1].lower()=="today" else 1 if m[1].lower()=="yesterday" else int(m[2])
    if n>5:
        return None
    earliest=now-dt.timedelta(days=n+2)
    return earliest.isoformat(), n+2


def workday_location(visible):
    # Read only the explicit location field, not a city mentioned in the JD.
    lines=[clean(x) for x in visible.splitlines() if clean(x)]
    for i,line in enumerate(lines):
        m=re.fullmatch(r"locations?\s*:?\s*(.*)",line,re.I)
        if not m:
            continue
        values=[m[1]] if m[1] else []
        for value in lines[i+1:i+8]:
            if re.match(r"^(?:time type|posted on|job requisition id|time left to apply|job type|apply|full time|part time|job description|about|qualifications|responsibilities)\b",value,re.I):
                break
            # Location strings are short. Stop rather than search prose.
            if len(value)>90 or value.endswith("."):
                break
            values.append(value)
        for value in values:
            if re.search(r"\bIndia\b",value,re.I) or INDIA_CITIES.search(value):
                return value
        return ""
    return ""


def pair_verified(board, link, title, pair):
    if not pair:
        return False
    url,markup,visible,headings,active=pair
    if not active or CLOSED.search(visible) or not requisition(url) or requisition(url)!=requisition(link):
        return False
    expected_host=("hdpc.fa.us2.oraclecloud.com" if board["id"]=="goldman_sachs_india" else "rsm.wd1.myworkdayjobs.com")
    if not canonical_url(url,{expected_host}) or (expected_host in WORKDAY_HOSTS and not re.fullmatch(r"/(?:[a-z]{2}-[A-Z]{2}/)?RSMCareers/job/[^?#]+_JR\d+(?:-\d+)?/?",urlsplit(url).path,re.I)):
        return False
    ids=labelled(visible,("Job Identification","Job Requisition ID","Job ID"))
    return bool(ids and {clean(x).upper() for x in ids}=={requisition(link)}
                and title_key(match_heading(title,headings,visible))==title_key(title)
                and (any(re.search(r"\bIndia\b|,\s*IN\s*$",v,re.I) for v in labelled(visible,LOCATION_LABELS))
                     if expected_host not in WORKDAY_HOSTS else workday_location(visible)))


def org_matches(row, portal):
    org = row.get("hiringOrganization")
    return isinstance(org, dict) and clean(org.get("name")).casefold() in {
        clean(x).casefold() for x in portal["aliases"]}


def detail_result(board, portal, link, title, markup, visible, now, apply_visible, headings=(), pair=None):
    if detail_url(portal, link) != link or CLOSED.search(visible):
        return None, "closed_or_invalid_detail"
    if not apply_visible:
        return None, "application_action_unverified"
    host = urlsplit(link).hostname
    title=match_heading(title,headings,visible)
    if not title:
        return None,"title_unverified"
    evidence="official_detail_date"
    date_window=None
    evidence_source=link
    # Both official boards expose a job-specific application link; the linked
    # public ATS detail is the authority for the posting date and eligibility.
    needs_pair=board["id"]=="goldman_sachs_india" or host=="jobs.rsmus.com" and bool(requisition(link))
    if needs_pair:
        if not pair_verified(board,link,title,pair):
            return None,"linked_ats_detail_unverified"
        evidence_source,markup,visible,_,_=pair
    workday=urlsplit(evidence_source).hostname in WORKDAY_HOSTS
    rows = extract(markup)
    if rows:
        # A structured row must have the same organization, listing and title.
        def same_row(r):
            target=canonical_url(urljoin(evidence_source,str(r.get("url",""))),{urlsplit(evidence_source).hostname})
            return bool(target and (target.rstrip("/")==evidence_source.rstrip("/") or
                workday and requisition(target) and requisition(target)==requisition(evidence_source)))
        variants = [r for r in rows if org_matches(r,portal) and same_row(r)
                    and title_key(r.get("title"))==title_key(title)]
        if len(variants)!=1:
            return None,"structured_identity_mismatch"
        row=dict(variants[0],hiringOrganization={"name":board["company"]},url=link)
        # For Workday invalid/absent exact dates must be handled by explicit
        # visible employer labels below, never discovery times.
        if not row.get("datePosted") and workday:
            rows=[]
    if not rows:
        dates = {exact_date(v) for v in labelled(visible, DATE_LABELS)}
        if workday:
            ids=labelled(visible,("Job Requisition ID",))
            if not ids or {x.upper() for x in ids}!={requisition(evidence_source)}:
                return None,"requisition_unverified"
            india=[workday_location(visible)] if workday_location(visible) else []
        else:
            india = [v for v in labelled(visible, LOCATION_LABELS)
                     if re.search(r"\bIndia\b|,\s*IN\s*$", v, re.I)]
        if len(dates)!=1 or "" in dates:
            age=labelled(visible,("Posted on",))
            bound=workday_bound(age[0],now) if workday and len(age)==1 else None
            if not bound:
                return None,"posting_date_unverified"
            date,date_window=bound
            evidence="workday_bounded_relative_date"
        else:
            date=next(iter(dates))
        if not india:
            if board["id"]=="bdo_india":
                cities=("Ahmedabad","Bengaluru","Bangalore","Chandigarh","Chennai","Coimbatore",
                        "Hyderabad","Kochi","Kolkata","Mumbai","New Delhi","Delhi","Gurugram","Gurgaon","Pune","Goa")
                india=[city+", India" for city in cities if re.search(r"\b"+re.escape(city)+r"\b",title,re.I)]
            if len(india)!=1:
                return None,"india_location_unverified"
        expiry_text=labelled(visible,("Apply Before","Application Deadline","Closing Date","End Date"))
        if workday:
            expiry_text=[re.sub(r"\s*\([^)]*days? left to apply\)\s*$","",v,flags=re.I) for v in expiry_text]
        expiry={exact_date(v) for v in expiry_text}
        if expiry_text and (len(expiry)!=1 or "" in expiry):
            return None,"expiry_unverified"
        expiry_value=dt.datetime.fromisoformat(next(iter(expiry))).replace(tzinfo=IST).isoformat() if expiry else None
        m=re.search(r"(?im)^\s*(?:qualifications?|education(?:al requirements?)?|minimum qualifications?|required qualifications?|eligibility|what you must have)\s*[:\-]?\s*(.*)$",visible)
        if not m:
            return None,"qualification_unverified"
        excerpt=re.split(r"(?im)^\s*(?:about (?:us|the company)|apply(?: now)?|similar jobs|benefits|share this job|certifications|required skills|job category)\s*$",visible[m.start():],maxsplit=1)[0][:7000]
        if workday:
            # Workday displays degree and specialization in a hyphenated form.
            excerpt=re.sub(r"\b(Bachelors|Masters)\s*-\s*(Accounting|Commerce|Economics|Finance|Business Administration)\b",lambda m:("Bachelor" if m[1].lower()=="bachelors" else "Master")+" of "+m[2],excerpt,flags=re.I)
        row={"title":title,"url":link,"hiringOrganization":{"name":board["company"]},
             "jobLocation":{"address":{"addressCountry":"IN","addressLocality":india[0]}},
             "datePosted":date,"description":excerpt,"validThrough":expiry_value}
    job = normalise(row,link,board["company"],{host},now,SOURCE)
    if not job or job.get("link")!=link:
        return None,"date_location_or_eligibility_rejected"
    job.update(key=job_key(board,link),source_board=board["id"],
               source_job_id=job_key(board,link).rsplit(":",1)[-1],
               date_evidence=evidence,current_index_member=True,
               application_action_verified=True)
    if evidence_source!=link:
        job["evidence_url"]=evidence_source
    if date_window is not None:
        job.update(date_window_days=date_window,date_observed_at=now.isoformat())
    return job,"verified"


def valid(job, cfg, now):
    board = boards(cfg).get(job.get("source_board"))
    if not board or board.get("approved_for_publishing") is not True:
        return False
    link = job.get("link", "")
    return bool(job.get("company")==board["company"] and job.get("source")==SOURCE
                and any(detail_url(p,link)==link for p in board["portals"])
                and job.get("key")==job_key(board,link)
                and job.get("source_job_id")==job_key(board,link).rsplit(":",1)[-1]
                and verified_date_evidence(job,board,now)
                and job.get("current_index_member") is True
                and job.get("application_action_verified") is True and fresh(job,now))


def verified_date_evidence(job,board,now):
    link=job.get("link","")
    evidence=job.get("evidence_url",link)
    if board["id"]=="goldman_sachs_india" or urlsplit(link).hostname=="jobs.rsmus.com" and requisition(link):
        expected="hdpc.fa.us2.oraclecloud.com" if board["id"]=="goldman_sachs_india" else "rsm.wd1.myworkdayjobs.com"
        if not canonical_url(evidence,{expected}) or not requisition(evidence) or requisition(evidence)!=requisition(link):
            return False
    if job.get("date_evidence")=="official_detail_date":
        return True
    if job.get("date_evidence")!="workday_bounded_relative_date" or urlsplit(evidence).hostname not in WORKDAY_HOSTS:
        return False
    observed=timestamp(job.get("date_observed_at"))
    earliest=timestamp(job.get("posted_at"))
    days=job.get("date_window_days")
    return bool(type(days) is int and 2<=days<=7 and observed and earliest
                and earliest==observed-dt.timedelta(days=days)
                and observed<=now and fresh(job,now))


def repair_due(cfg,state):
    previous=state.get("adapter_health",{}).get("employer_expansion",{})
    return {i for i in REPAIRED.intersection(boards(cfg)) if i in previous and previous[i].get("revision")!=REVISION}


def due(cfg, state, now, mode):
    item = next((s for s in cfg.get("sources",[]) if s.get("id")=="employer_expansion"), {})
    if not item.get("enabled") or not boards(cfg):
        return False
    last = timestamp(state.get("source_polls",{}).get("employer_expansion"))
    return mode=="preview" or not last or now-last >= dt.timedelta(hours=item.get("interval_hours",12)) or bool(repair_due(cfg,state))


def probe(board, now, prior=None, *, seconds=38):
    """One isolated public browser per employer; no persistent session."""
    prior = prior or {}
    report = {"status":"partial", "window_verified":False, "candidates":0,
              "checked":0, "matches":0, "jobs":[], "outcomes":{}, "last_attempt":now.isoformat(),"revision":REVISION}
    retry = timestamp(prior.get("retry_after"))
    if retry and retry>now:
        return {**report,"status":"cooldown","retry_after":retry.isoformat()}
    deadline = time.monotonic()+seconds
    outcomes = Counter()
    seen = {}
    blocked_hosts = set()
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            def reader(host):
                if host in blocked_hosts:
                    raise RuntimeError("host_restricted")
                try:
                    text=fetch("https://"+host+"/robots.txt",host,deadline)
                    if not re.search(r"(?im)^\s*user-agent\s*:",text):
                        raise RuntimeError("robots_unknown")
                except HTTPError as exc:
                    if exc.code!=404:
                        raise
                    text="User-agent: *\nDisallow:"
                rules=RobotFileParser();rules.parse(text.splitlines())
                delay=max(2,rules.crawl_delay(UA) or rules.crawl_delay("*") or 0)
                context=browser.new_context(user_agent=UA+"/1.3")
                page=context.new_page()
                blocked=[]
                def route_guard(route):
                    request=route.request
                    if request.is_navigation_request() and request.frame==page.main_frame:
                        if not canonical_url(request.url,{host}) or not permitted(text,request.url):
                            blocked.append("navigation_not_permitted")
                            route.abort();return
                    if request.resource_type in {"image","font","media"}:
                        route.abort();return
                    route.continue_()
                page.route("**/*",route_guard)
                def response_seen(response):
                    if urlsplit(response.url).hostname==host and response.status in BLOCK_CODES:
                        blocked.append("HTTP_"+str(response.status))
                page.on("response",response_seen)
                def visit(url,index_portal=None,title=""):
                    if blocked or time.monotonic()+delay+2>=deadline or not permitted(text,url):
                        return None
                    time.sleep(delay)
                    response=page.goto(url,wait_until="domcontentloaded",timeout=min(10000,max(1000,int((deadline-time.monotonic())*1000))))
                    if not response or response.status>=400 or blocked or CHALLENGE.search(clean(page.title())):
                        if response and response.status in BLOCK_CODES:
                            blocked.append("HTTP_"+str(response.status))
                        if CHALLENGE.search(clean(page.title())):
                            blocked.append("challenge")
                        return None
                    for _ in range(9):
                        if blocked or time.monotonic()+2>=deadline:
                            break
                        if index_portal:
                            if candidates(index_portal,page.content()):
                                break
                        else:
                            headings=visible_headings(page)
                            body=page.locator("body").inner_text(timeout=1000)
                            if CLOSED.search(body) or match_heading(title,headings,body) and application_controls(page,title):
                                # A rendered heading/action alone may precede
                                # the posting fields on an asynchronously hydrated page.
                                if labelled(body,DATE_LABELS) or host in {"higher.gs.com","jobs.rsmus.com"}:
                                    break
                        page.wait_for_timeout(500)
                    if blocked or not canonical_url(page.url,{host}) or not permitted(text,page.url):
                        return None
                    if CHALLENGE.search(clean(page.title())):
                        blocked.append("challenge")
                        return None
                    return page.content(),page.locator("body").inner_text(timeout=2000)
                def close():
                    context.close()
                    if blocked:
                        blocked_hosts.add(host)
                        outcomes["access_restricted"]+=1
                return page,visit,close,blocked,delay

            def visible_headings(page):
                return [clean(e.inner_text(timeout=700)) for e in page.get_by_role("heading",level=1).all()[:8]
                        if e.is_visible()]

            def application_controls(page,title):
                result=[]
                for role in ("button","link"):
                    for e in page.get_by_role(role,name=APPLY).all()[:12]:
                        if not e.is_visible() or not e.is_enabled():
                            continue
                        label=clean(e.get_attribute("aria-label",timeout=700) or e.inner_text(timeout=700))
                        if not APPLY.fullmatch(label):
                            continue
                        suffix=re.fullmatch(r"Apply(?: now)? for (.+)",label,re.I)
                        if suffix and suffix[1].casefold() not in {"this job","this position"} and not title_agrees(title,suffix[1]):
                            continue
                        result.append(e.get_attribute("href",timeout=700) or "")
                return result

            def read_pair(board,link,title,hrefs):
                target=public_pair(board,link,hrefs)
                if not target:
                    return None
                page,visit,close,blocked,_=reader(urlsplit(target).hostname)
                try:
                    data=visit(target,title=title)
                    if not data or not requisition(page.url) or requisition(page.url)!=requisition(link):
                        return None
                    return page.url,*data,visible_headings(page),bool(application_controls(page,title))
                finally:
                    close()

            def scan_portal(portal):
                index=portal["index"]
                host=urlsplit(index).hostname
                if host in blocked_hosts:
                    return
                page,visit,close,blocked,delay=reader(host)
                try:
                    data=visit(index,index_portal=portal)
                    if not data:
                        outcomes["index_unavailable"]+=1
                        return
                    found=candidates(portal,data[0])
                    report["candidates"]+=len(found)
                    if not found:
                        outcomes["index_no_recognised_links"]+=1
                        return
                    ordered=sorted(found.items(),key=lambda pair:(not bool(PRIORITY.search(pair[1])),
                        board["id"]=="genpact_india" and not bool(re.search(r"India|Noida|Gurugram|Bangalore|Hyderabad|Kolkata|Mumbai|Pune",pair[0],re.I))))
                    # Rotate bounded samples, rather than certify an incomplete window.
                    start=(int(now.timestamp()//43200)*4)%len(ordered) if prior.get("revision")==REVISION else 0
                    ordered=ordered[start:]+ordered[:start]
                    for link,title in ordered[:4]:
                        if blocked or time.monotonic()+delay+2>=deadline:
                            break
                        try:
                            detail=visit(link,title=title)
                            if not detail or not same_listing(portal,link,page.url):
                                outcomes["detail_unavailable"]+=1
                                continue
                            report["checked"]+=1
                            # Match actual H1 text, then the visible apply control.
                            headings=visible_headings(page)
                            heading=match_heading(title,headings,detail[1]) or title
                            controls=application_controls(page,heading)
                            pair=None
                            if controls and (board["id"]=="goldman_sachs_india" or host=="jobs.rsmus.com" and requisition(link)):
                                try:
                                    pair=read_pair(board,link,heading,controls)
                                except HTTPError as exc:
                                    if exc.code in BLOCK_CODES:
                                        blocked_hosts.add(urlsplit(public_pair(board,link,controls)).hostname)
                                        outcomes["access_restricted"]+=1
                                    else:
                                        outcomes["linked_ats_http_error"]+=1
                                except RuntimeError as exc:
                                    outcomes["robots_restricted" if str(exc).startswith("robots_") else "linked_ats_navigation_error"]+=1
                                except Exception:
                                    outcomes["linked_ats_navigation_error"]+=1
                            job,reason=detail_result(board,portal,link,title,*detail,now,bool(controls),headings,pair)
                            outcomes[reason]+=1
                            if job:
                                seen[job["key"]]=job
                        except Exception:
                            outcomes["detail_navigation_error"]+=1
                finally:
                    close()
            portals=board["portals"]
            offset=int(now.timestamp()//43200)%len(portals) if prior.get("revision")==REVISION else (1 if board["id"]=="rsm_india" else 0)
            for portal in portals[offset:]+portals[:offset]:
                if time.monotonic()+5>=deadline:
                    outcomes["deferred_portal"]+=1
                    break
                try:
                    scan_portal(portal)
                except HTTPError as exc:
                    outcomes["access_restricted" if exc.code in BLOCK_CODES else "http_error"]+=1
                    if exc.code in BLOCK_CODES:
                        blocked_hosts.add(urlsplit(portal["index"]).hostname)
                except RuntimeError as exc:
                    outcomes["robots_restricted" if str(exc).startswith("robots_") else "navigation_error"]+=1
                except Exception:
                    outcomes["navigation_error"]+=1
            browser.close()
    except Exception as exc:
        outcomes["browser_or_probe_error"]+=1
        report["error"]=type(exc).__name__
    report.update(jobs=list(seen.values()) if board.get("approved_for_publishing") is True else [],matches=len(seen),outcomes=dict(outcomes))
    if seen:
        report["status"]="sample_verified"
    elif outcomes["access_restricted"] or outcomes["robots_restricted"]:
        report["status"]="access_restricted"
        report["retry_after"]=(now+dt.timedelta(hours=24)).isoformat()
    elif report["checked"]:
        report["status"]="details_unverified"
    elif report["candidates"]:
        report["status"]="detail_budget_or_access"
    else:
        report["status"]="index_unverified"
    return report


def collect(now,cfg,health):
    selected=boards(cfg)
    try:
        payload=json.loads(PATH.read_text())
        at=timestamp(payload.get("at"))
        if not at or not now-dt.timedelta(minutes=10)<=at<=now:
            raise ValueError("stale expansion sample")
        reports=payload["reports"]
    except (OSError,ValueError,TypeError,KeyError):
        reports={}
    jobs=[]
    for ident,b in selected.items():
        if ident not in reports and reports and payload.get("targeted_retry") and ident in health:
            continue
        r=reports.get(ident,{})
        health[ident]={k:r[k] for k in ("status","window_verified","candidates","checked","matches",
                                      "outcomes","retry_after","last_attempt","revision") if k in r}
        health[ident].setdefault("status","artifact_missing")
        health[ident]["window_verified"]=False
        health[ident]["approval"]="publish" if b.get("approved_for_publishing") else "pilot_only"
        if r.get("status")=="sample_verified":
            jobs.extend(j for j in r.get("jobs",[]) if valid(j,cfg,now))
    return jobs


def main():
    cfg=json.loads(Path("config/sources.json").read_text())
    try:
        state=json.loads(Path("data/publishing-state.json").read_text())
    except (OSError,ValueError):
        state={}
    now=dt.datetime.now(dt.timezone.utc)
    if not due(cfg,state,now,os.getenv("MODE","preview")):
        print("Employer expansion: not due.")
        return
    previous=state.get("adapter_health",{}).get("employer_expansion",{})
    selected=boards(cfg)
    last=timestamp(state.get("source_polls",{}).get("employer_expansion"))
    interval=next((x.get("interval_hours",12) for x in cfg.get("sources",[]) if x.get("id")=="employer_expansion"),12)
    targeted=os.getenv("MODE","preview")!="preview" and last and now-last<dt.timedelta(hours=interval) and bool(repair_due(cfg,state))
    if targeted:
        selected={i:b for i,b in selected.items() if i in repair_due(cfg,state)}
    # Four independent employers per wave: bounded wall time, no shared cookies.
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        pending={executor.submit(probe,b,now,previous.get(i)):i for i,b in selected.items()}
        reports={}
        for future in concurrent.futures.as_completed(pending):
            ident=pending[future]
            try:
                reports[ident]=future.result()
            except Exception as exc:
                reports[ident]={"status":"probe_error","error":type(exc).__name__,"window_verified":False,"jobs":[]}
    tmp=PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"at":dt.datetime.now(dt.timezone.utc).isoformat(),"reports":reports,"targeted_retry":bool(targeted)}))
    tmp.replace(PATH)
    print("Employer expansion pilot completed; detailed results remain private.")


if __name__=="__main__":
    main()
