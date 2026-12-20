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
APPLY = re.compile(r"^(?:apply(?: now| for this job| for this position)?|start application)$", re.I)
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


def job_key(board, link):
    return "expansion:" + board["id"] + ":" + hashlib.sha256(link.encode()).hexdigest()[:32]


def org_matches(row, portal):
    org = row.get("hiringOrganization")
    return isinstance(org, dict) and clean(org.get("name")).casefold() in {
        clean(x).casefold() for x in portal["aliases"]}


def detail_result(board, portal, link, title, markup, visible, now, apply_visible):
    if detail_url(portal, link) != link or CLOSED.search(visible):
        return None, "closed_or_invalid_detail"
    if not apply_visible:
        return None, "application_action_unverified"
    host = urlsplit(link).hostname
    rows = extract(markup)
    # Authoritative structured metadata must be for the exact indexed listing,
    # not recommendations or a company-wide list.
    if rows:
        variants = [r for r in rows if org_matches(r, portal)
                    and detail_url(portal, r.get("url", "")) == link
                    and clean(r.get("title")).casefold() == clean(title).casefold()]
        if len(variants) != 1:
            return None, "structured_identity_mismatch"
        row = dict(variants[0], hiringOrganization={"name":board["company"]}, url=link)
    else:
        # Visible fallback requires the exact indexed title, a unique explicit
        # posting date, India in the labelled locality, and role qualifications.
        if clean(title).casefold() not in {clean(x).casefold() for x in visible.splitlines()}:
            return None, "title_unverified"
        dates = {exact_date(v) for v in labelled(visible, DATE_LABELS)}
        india = [v for v in labelled(visible, LOCATION_LABELS)
                 if re.search(r"\bIndia\b|,\s*IN\s*$", v, re.I)]
        if len(dates) != 1 or "" in dates:
            return None, "posting_date_unverified"
        if not india:
            # BDO's official India site commonly names the office directly in
            # the job-specific heading (not in a generic Location field).
            if board["id"]=="bdo_india":
                cities=("Ahmedabad","Bengaluru","Bangalore","Chandigarh","Chennai","Coimbatore",
                        "Hyderabad","Kochi","Kolkata","Mumbai","New Delhi","Delhi","Gurugram","Gurgaon","Pune","Goa")
                headings=[v for v in visible.splitlines() if clean(v).casefold()==clean(title).casefold()
                          or clean(title).casefold() in clean(v).casefold()]
                # Only accept an actual city in the matching job heading;
                # the general About Company description lists every office.
                india=[city+", India" for city in cities if any(re.search(r"\b"+re.escape(city)+r"\b",v,re.I) for v in headings)]
            if len(india)!=1:
                return None, "india_location_unverified"
        expiry_text = labelled(visible, ("Apply Before", "Application Deadline", "Closing Date"))
        expiry = {exact_date(v) for v in expiry_text}
        if expiry_text and (len(expiry) != 1 or "" in expiry):
            return None, "expiry_unverified"
        m = re.search(r"(?im)^\s*(?:qualifications?|education(?:al requirements?)?|minimum qualifications?|required qualifications?|eligibility|what you must have)\s*[:\-]?\s*(.*)$", visible)
        if not m:
            return None, "qualification_unverified"
        excerpt = re.split(r"(?im)^\s*(?:about (?:us|the company)|apply(?: now)?|similar jobs|benefits|share this job)\s*$", visible[m.start():], maxsplit=1)[0][:7000]
        row = {"title":title, "url":link, "hiringOrganization":{"name":board["company"]},
               "jobLocation":{"address":{"addressCountry":"IN","addressLocality":india[0]}},
               "datePosted":next(iter(dates)), "description":excerpt,
               "validThrough":next(iter(expiry)) if expiry else None}
    job = normalise(row, link, board["company"], {host}, now, SOURCE)
    if not job or job.get("link") != link:
        return None, "date_location_or_eligibility_rejected"
    job.update(key=job_key(board,link),source_board=board["id"],
               source_job_id=job_key(board,link).rsplit(":",1)[-1],
               date_evidence="official_detail_date", current_index_member=True,
               application_action_verified=True)
    return job, "verified"


def valid(job, cfg, now):
    board = boards(cfg).get(job.get("source_board"))
    if not board or board.get("approved_for_publishing") is not True:
        return False
    link = job.get("link", "")
    return bool(job.get("company")==board["company"] and job.get("source")==SOURCE
                and any(detail_url(p,link)==link for p in board["portals"])
                and job.get("key")==job_key(board,link)
                and job.get("source_job_id")==job_key(board,link).rsplit(":",1)[-1]
                and job.get("date_evidence")=="official_detail_date"
                and job.get("current_index_member") is True
                and job.get("application_action_verified") is True and fresh(job,now))


def due(cfg, state, now, mode):
    item = next((s for s in cfg.get("sources",[]) if s.get("id")=="employer_expansion"), {})
    if not item.get("enabled") or not boards(cfg):
        return False
    last = timestamp(state.get("source_polls",{}).get("employer_expansion"))
    return mode=="preview" or not last or now-last >= dt.timedelta(hours=item.get("interval_hours",12))


def probe(board, now, prior=None, *, seconds=38):
    """One isolated public browser per employer; no persistent session."""
    prior = prior or {}
    report = {"status":"partial", "window_verified":False, "candidates":0,
              "checked":0, "matches":0, "jobs":[], "outcomes":{}, "last_attempt":now.isoformat()}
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
            def scan_portal(portal):
                index=portal["index"]
                host=urlsplit(index).hostname
                if host in blocked_hosts:
                    return
                try:
                    text=fetch("https://"+host+"/robots.txt",host,deadline)
                    if not re.search(r"(?im)^\s*user-agent\s*:",text):
                        raise RuntimeError("robots_unknown")
                except HTTPError as exc:
                    if exc.code!=404:
                        raise
                    text="User-agent: *\nDisallow:"
                if not permitted(text,index):
                    raise RuntimeError("robots_disallowed")
                rules=RobotFileParser();rules.parse(text.splitlines())
                delay=max(2,rules.crawl_delay(UA) or rules.crawl_delay("*") or 0)
                context=browser.new_context(user_agent=UA+"/1.3")
                page=context.new_page()
                blocked=[]
                def route_guard(route):
                    request=route.request
                    # Only the reviewed host may receive top-level navigation.
                    if request.is_navigation_request() and request.frame==page.main_frame:
                        if not canonical_url(request.url,{host}) or not permitted(text,request.url):
                            blocked.append("navigation_not_permitted")
                            route.abort();return
                    # Do not use social/advertising/personalization endpoints.
                    if request.resource_type in {"image","font","media"}:
                        route.abort();return
                    route.continue_()
                page.route("**/*",route_guard)
                def response_seen(response):
                    if urlsplit(response.url).hostname==host and response.status in BLOCK_CODES:
                        blocked.append("HTTP_"+str(response.status))
                page.on("response",response_seen)
                def visit(url,is_index=False):
                    if blocked or time.monotonic()+delay+2>=deadline or not permitted(text,url):
                        return None
                    time.sleep(delay)
                    response=page.goto(url,wait_until="domcontentloaded",timeout=min(10000,max(1000,int((deadline-time.monotonic())*1000))))
                    if not response or response.status>=400 or blocked or CHALLENGE.search(clean(page.title())):
                        if response and response.status in BLOCK_CODES:
                            blocked.append("HTTP_"+str(response.status))
                        return None
                    if is_index:
                        for _ in range(7):
                            if blocked or candidates(portal,page.content()) or time.monotonic()+2>=deadline:
                                break
                            page.wait_for_timeout(700)
                    if blocked or not canonical_url(page.url,{host}) or not permitted(text,page.url):
                        return None
                    return page.content(),page.locator("body").inner_text(timeout=2500)
                try:
                    data=visit(index,True)
                    if not data:
                        outcomes["index_unavailable"]+=1
                        return
                    found=candidates(portal,data[0])
                    report["candidates"]+=len(found)
                    if not found:
                        outcomes["index_no_recognised_links"]+=1
                        return
                    ordered=sorted(found.items(),key=lambda pair:not bool(PRIORITY.search(pair[1])))
                    # Rotate bounded samples, rather than certify an incomplete window.
                    start=(int(now.timestamp()//43200)*4)%len(ordered)
                    ordered=ordered[start:]+ordered[:start]
                    for link,title in ordered[:4]:
                        if blocked or time.monotonic()+delay+2>=deadline:
                            break
                        try:
                            detail=visit(link)
                            if not detail or detail_url(portal,page.url)!=link:
                                outcomes["detail_unavailable"]+=1
                                continue
                            report["checked"]+=1
                            # Visible enabled Apply link/button only; never click.
                            apply_visible=any(e.is_visible() and e.is_enabled()
                                for role in ("button","link") for e in page.get_by_role(role,name=APPLY).all()[:8])
                            job,reason=detail_result(board,portal,link,title,*detail,now,apply_visible)
                            outcomes[reason]+=1
                            if job:
                                seen[job["key"]]=job
                        except Exception:
                            outcomes["detail_navigation_error"]+=1
                finally:
                    context.close()
                    if blocked:
                        blocked_hosts.add(host)
                        outcomes["access_restricted"]+=1
            portals=board["portals"]
            offset=int(now.timestamp()//43200)%len(portals)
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
        r=reports.get(ident,{})
        health[ident]={k:r[k] for k in ("status","window_verified","candidates","checked","matches",
                                      "outcomes","retry_after","last_attempt") if k in r}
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
    tmp.write_text(json.dumps({"at":dt.datetime.now(dt.timezone.utc).isoformat(),"reports":reports}))
    tmp.replace(PATH)
    print("Employer expansion pilot completed; detailed results remain private.")


if __name__=="__main__":
    main()
