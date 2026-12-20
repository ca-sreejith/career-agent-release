"""Read-only browser pilot for accessible official career sites.

No accounts, proxy, challenge solving, stealth, or direct internal endpoints.
A missing posting date or explicit qualification is a reason to withhold.
"""
import datetime as dt
import json
import os
import re
import time
from urllib.parse import urlsplit,urljoin
from urllib.error import HTTPError
from urllib.robotparser import RobotFileParser
from scripts.official_careers import fetch,permitted,UA
from scripts.public_big4 import PORTALS,index_links,listing_link,normalise_detail,requisition_id
from scripts.preview_jobs import clean,timestamp
from scripts.structured_jobs import normalise,canonical_url,extract,microdata_fields,locations
from scripts.employer_qualifications import classify
from scripts.youth4work import FEE
from scripts.delivery_rules import fresh,IST

PILOTS=("pwc_india_public","pwc_ac","pwc_sdc","kpmg_india","kpmg_kgs_public","kpmg_kdn_public","pwc_workday_public","ey_early_yello")
FINANCE_TITLE=re.compile(r"\b(?:finance|financial|account(?:ing|ant|s)?|audit|tax|assurance|treasury|valuation|transaction|risk|chartered|commerce|fp&a|transfer pricing)\b",re.I)
PWC_INDIA_INDEXES=(
    "https://jobs-ta.pwc.com/global/en/ACs-in-India-tax-jobs",
    "https://jobs-ta.pwc.com/global/en/ACs-in-India-assurance-jobs",
    "https://jobs-ta.pwc.com/global/en/ACs-in-India-business-services-jobs",
)
BLOCK_CODES={401,403,429}

def pilot_index(portal,now):
    if portal=="pwc_ac":
        # Rotate every two hours on the same public employer host.
        return PWC_INDIA_INDEXES[(int(now.timestamp())//7200)%len(PWC_INDIA_INDEXES)]
    if portal=="kpmg_kgs_public":
        # Public Oracle search UI exposes the "Less than 7 days" facet.
        # This observed URL is a read-only filter, not an internal API.
        return "https://ejgk.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3/jobs?lastSelectedFacet=POSTING_DATES&mode=location&selectedPostingDatesFacet=7"
    return PORTALS[portal][1]
CHALLENGE=re.compile(r"^(?:access denied|verify (?:that )?you are human|just a moment|security check|request blocked|captcha)\b",re.I)

def exact_date(value):
    s=clean(value)
    # Oracle displays a date and local time on one line. Keep the explicit
    # calendar date, not a guessed timezone.
    s=re.sub(r",?\s+\d{1,2}:\d{2}\s*(?:AM|PM)?$","",s,flags=re.I)
    for fmt in ("%m/%d/%Y","%d %B %Y","%d %b %Y","%B %d, %Y","%b %d, %Y","%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s,fmt).date().isoformat()
        except ValueError:
            pass
    return ""

def labelled(text,labels):
    # Only read explicitly labelled fields, never infer posting from search time.
    p=re.compile(r"(?im)^[ \t]*(?:"+"|".join(re.escape(x) for x in sorted(labels,key=len,reverse=True))+r")(?!\w)[ \t]*[:\-]?[ \t]*(?:\n[ \t]*)?([^\n]+)")
    return [clean(x) for x in p.findall(text) if clean(x)]

def text_detail(portal,link,title,text,now):
    company,index=PORTALS[portal]
    if listing_link(portal,link)!=link:
        return None
    # Match the title to a rendered detail heading before considering fields.
    if clean(title).casefold() not in {clean(x).casefold() for x in text.splitlines()}:
        return None
    dates={exact_date(x) for x in labelled(text,("Posting Date","Date Posted","Posted Date","Job Posting Date","Posted on"))}
    dates.discard("")
    geos=labelled(text,("Location","Locations","Job Location","Primary Location","Country/Region"))
    india=[g for g in geos if re.search(r"\bIndia\b|,\s*IN\s*$",g,re.I)]
    expiry_labels=labelled(text,("Apply Before","Application Deadline","Closing Date"))
    expires={exact_date(x) for x in expiry_labels}
    if expiry_labels and ("" in expires or len(expires)!=1):
        return None
    # Date-only deadline is treated conservatively, as soon as the local date begins.
    expiry=(dt.datetime.fromisoformat(next(iter(expires))).replace(tzinfo=IST).isoformat() if expires else None)
    if len(dates)!=1 or not india or not fresh({"date":next(iter(dates)),"expires_at":expiry},now):
        return None
    ident=requisition_id(portal,link)
    ids=labelled(text,("Job Identification","Job ID","Requisition ID"))
    if not ident or (ids and ident.casefold() not in {x.casefold() for x in ids}):
        return None
    if re.search(r"(?im)^(?:this (?:job|position) (?:is no longer available|has expired|is closed)|applications closed)\s*$",text):
        return None
    # Isolate actual eligibility text, not global career-site boilerplate.
    m=re.search(r"(?im)^\s*(?:qualifications?|education(?:al requirements?)?|minimum qualifications?|required qualifications?|what you must have|to qualify for (?:this|the) role)\s*[:\-]?\s*(.*)$",text)
    if not m:
        return None
    excerpt=text[m.start():]
    end=re.search(r"(?im)^\s*(?:about (?:us|the company|KPMG|PwC|Deloitte)|apply now|similar jobs|benefits|share this job|job identification|job info)\s*$",excerpt)
    if end:
        excerpt=excerpt[:end.start()]
    if len(excerpt)>7000:
        excerpt=excerpt[:7000]
    row={"title":title,"url":link,"datePosted":next(iter(dates)),
         "hiringOrganization":{"name":company},"jobLocation":{"address":{"addressCountry":"IN","addressLocality":india[0]}},
         "description":excerpt,"validThrough":expiry}
    j=normalise(row,link,company,{urlsplit(index).hostname},now,"Official public careers preview")
    if j:
        j["source_board"]=portal
        j["source_job_id"]=ident
        j["key"]="public_big4:"+portal+":"+ident
    return j

def detail_diagnostics(markup,visible,title):
    """Log field presence only, never raw page bodies or applicant data."""
    rows=extract(markup)
    fields,scope=microdata_fields(markup)
    return {"structured_postings":len(rows),"microdata_scope":scope,
            "structured_india_location":any(bool(locations(j)) for j in rows),
            "structured_qualification":any(bool(classify(j.get("title",""),str(j.get("description") or "")+"\nQualifications: "+str(j.get("qualifications") or "")+"\nEducation: "+str(j.get("educationRequirements") or ""))["qualifications"]) for j in rows),
            "structured_employer_present":any(bool(j.get("hiringOrganization")) for j in rows),
            "structured_date":any(bool(j.get("datePosted")) for j in rows),
            "microdata_date":bool(fields.get("datePosted")),
            "visible_posting_date":bool(labelled(visible,("Posting Date","Date Posted","Posted Date","Job Posting Date","Posted on"))),
            "visible_location":bool(labelled(visible,("Location","Locations","Job Location","Primary Location","Country/Region"))),
            "visible_qualification_heading":bool(re.search(r"(?im)^\s*(?:qualifications?|education(?:al requirements?)?|minimum qualifications?|required qualifications?|what you must have|to qualify for (?:this|the) role)\b",visible)),
            "index_title_matches_line":clean(title).casefold() in {clean(x).casefold() for x in visible.splitlines()}}

def safe_redirect(url,host,rules):
    u=urlsplit(url)
    return bool(canonical_url(url,{host}) and permitted(rules,url))

def probe(browser,portal,now,limit=4,emit_jobs=False,crosscheck_workday=False,link_only=False):
    company,base_index=PORTALS[portal]
    index=pilot_index(portal,now)
    host=urlsplit(base_index).hostname
    result={"portal":portal,"status":"not_checked","candidates":0,"details":0,"matches":0,"sample":[]}
    deadline=time.monotonic()+(115 if emit_jobs else 75)
    workday_reader=None
    if crosscheck_workday:
        if portal!="pwc_india_public" or link_only and emit_jobs:
            raise ValueError("paired verification restricted to PwC India; link-only never publishes")
        from scripts.pwc_crosscheck import APPLY, WORKDAY_HOST, WorkdayReader, WorkdayRestricted, verify_pair, workday_detail
        result.update(workday_links=0,workday_checked=0,pair_outcomes={})
    try:
        try:
            rules=fetch("https://"+host+"/robots.txt",host,deadline)
        except HTTPError as e:
            if e.code!=404:
                raise
            rules="User-agent: *\nDisallow:"
            result["robots"]="404_not_present"
        else:
            if not re.search(r"(?im)^\s*user-agent\s*:",rules):
                result["robots"]="unrecognized_response"
                raise RuntimeError("robots unavailable")
        if not permitted(rules,index):
            result["status"]="robots_disallowed"
            return result
        rp=RobotFileParser();rp.parse(rules.splitlines())
        delay=max(2,rp.crawl_delay(UA) or rp.crawl_delay("*") or 0)
        context=browser.new_context(user_agent=UA+"/1.3")
        blocked=[]
        # Guard top-level navigations, including same-host redirect targets.
        # Subresources are loaded normally by the public page; no API replay.
        def guard(route):
            req=route.request
            # The PwC India context must never contact Workday implicitly;
            # the second host has its own independent guarded reader.
            if crosscheck_workday and urlsplit(req.url).hostname==WORKDAY_HOST:
                if req.is_navigation_request() and req.frame==page.main_frame:
                    blocked.append("unexpected_workday_navigation")
                route.abort()
                return
            if req.is_navigation_request() and req.frame==page.main_frame and not safe_redirect(req.url,host,rules):
                blocked.append("navigation_not_permitted")
                route.abort()
            else:
                route.continue_()
        def response_seen(response):
            if urlsplit(response.url).hostname==host and response.status in BLOCK_CODES:
                blocked.append("HTTP_"+str(response.status))
        page=context.new_page()
        page.route("**/*",guard)
        page.on("response",response_seen)
        def visit(url,expect_links=False):
            if blocked or time.monotonic()+delay+2>=deadline:
                return None,None
            time.sleep(delay)
            resp=page.goto(url,wait_until="domcontentloaded",timeout=min(15000,int((deadline-time.monotonic())*1000)))
            if not resp or resp.status>=400 or blocked or not safe_redirect(page.url,host,rules):
                result["navigation_http"]=resp.status if resp else None
                result["navigation_destination_host"]=urlsplit(page.url).hostname
                result["navigation_destination_permitted"]=safe_redirect(page.url,host,rules)
                return None,None
            # Bounded wait for the rendered links, without scrolling or interaction.
            for _ in range(26 if expect_links else 4):
                if blocked or time.monotonic()+1>=deadline:
                    break
                page.wait_for_timeout(800)
                if expect_links and index_links(portal,page.content()):
                    break
            if blocked or CHALLENGE.search(clean(page.title())):
                blocked.append("access_restriction")
                return None,None
            return page.content(),page.locator("body").inner_text(timeout=3000)
        try:
            markup,body=visit(index,True)
            if not markup:
                result.update(status="access_or_navigation_failed",reason=blocked)
                return result
            result["requested_index"]=index
            result["final_index"]=page.url
            candidates=index_links(portal,markup)
            result["candidates"]=len(candidates)
            result["rendered_bytes"]=len(markup)
            result["rendered_anchor_count"]=page.locator("a[href]").count()
            result["table_rows"]=page.locator("table tbody tr").count()
            if portal=="pwc_india_public" and result["table_rows"] and not candidates:
                # Diagnostic only: DOM structure and public links from one job row.
                row=page.locator("table tbody tr").first
                result["row_controls"]=row.evaluate("""r => Array.from(r.querySelectorAll('a,button,[role=button]')).map(e => ({tag:e.tagName,text:(e.innerText||'').slice(0,80),href:e.getAttribute('href'),dataAttrs:Array.from(e.attributes).filter(a=>a.name.startsWith('data-')).map(a=>a.name)}))""")
            result["visible_jobs_count"]=bool(re.search(r"\b\d+\s+Open Jobs\b|Showing\s+\d+\s+to\s+\d+\s+of\s+\d+\s+jobs",body,re.I))
            advertised=re.search(r"\b([0-9,]+)\s+Open Jobs\b", body, re.I)
            if advertised:
                result["advertised_open_jobs"]=int(advertised.group(1).replace(",",""))
            result["finance_title_candidates"]=sum(bool(FINANCE_TITLE.search(t)) for t in candidates.values())
            result["detail_diagnostics"]=[]
            ordered=sorted(candidates.items(),key=lambda item:not bool(FINANCE_TITLE.search(item[1])))
            if emit_jobs and len(ordered)>limit:
                # Keep two head entries, then rotate across the remaining
                # employer-observed candidates. This is not complete pagination.
                tail=ordered[2:]
                start=((int(now.timestamp())//7200)*max(1,limit-2))%len(tail)
                ordered=ordered[:2]+tail[start:]+tail[:start]
            for link,title in ordered[:limit]:
                if blocked or time.monotonic()+delay+3>=deadline:
                    break
                try:
                    detail,visible=visit(link)
                except Exception as exc:
                    # A timed-out detail must not cancel other candidates, nor
                    # end up reading a previous page's DOM.
                    result.setdefault("detail_errors",[]).append(type(exc).__name__)
                    if blocked:
                        break
                    continue
                if not detail:
                    if blocked:
                        break
                    continue
                result["details"]+=1
                # A live employer index/detail pair plus an actual Apply action
                # is mandatory for production; no application is submitted.
                apply_visible=bool(re.search(r"(?im)^\s*(?:apply(?: now| for this job)?|start application)\s*$",visible))
                if crosscheck_workday:
                    # Only a visible anchor on this precise employer detail
                    # can select the corresponding Workday public detail.
                    anchors=page.get_by_role("link",name=APPLY).all()
                    hrefs=[a.get_attribute("href") for a in anchors if a.is_visible()]
                    hrefs=[h for h in hrefs if h]
                    target=workday_detail(link,hrefs)
                    j=None
                    outcome="unmatched_apply_link"
                    if target:
                        result["workday_links"]+=1
                        if link_only:
                            outcome="observed_exact_apply_link"
                            result.setdefault("linked_requisitions",[]).append({"india_id":requisition_id(portal,link),"workday_id":requisition_id("pwc_workday_public",target)})
                            result["pair_outcomes"][outcome]=result["pair_outcomes"].get(outcome,0)+1
                            continue
                        try:
                            if workday_reader is None:
                                workday_reader=WorkdayReader(browser,deadline)
                            markup_w,visible_w,apply_w=workday_reader.read(target)
                            result["workday_checked"]+=1
                            outcome,j=verify_pair(link,title,detail,visible,hrefs,target,markup_w,visible_w,apply_w,now)
                        except WorkdayRestricted as exc:
                            result["workday_restriction"]=str(exc)
                            blocked.append("workday_access_restricted")
                            outcome="workday_access_restricted"
                        except TimeoutError:
                            outcome="paired_budget_exhausted"
                        except Exception as exc:
                            outcome="workday_read_or_schema_error"
                            result.setdefault("workday_errors",[]).append(type(exc).__name__)
                            # An unknown navigation error is not permission to
                            # retry further links within this same run.
                            blocked.append("workday_read_or_schema_error")
                    result["pair_outcomes"][outcome]=result["pair_outcomes"].get(outcome,0)+1
                    apply_visible=bool(j)
                else:
                    j=normalise_detail(portal,link,title,detail,now) or text_detail(portal,link,title,visible,now)
                    if not apply_visible:
                        j=None
                if not j:
                    diag=detail_diagnostics(detail,visible,title)
                    diag["apply_visible"]=apply_visible
                    # Public structured fields reveal why previous verification
                    # failed, without retaining the description or personal data.
                    rows=extract(detail)
                    diag["date_values"]=[str(r.get("datePosted",""))[:40] for r in rows[:2]]
                    diag["expiry_values"]=[str(r.get("validThrough",""))[:40] for r in rows[:2]]
                    diag["job_url"]=link
                    diag["requisition_id"]=requisition_id(portal,link)
                    diag["same_requisition"]=bool(requisition_id(portal,link)) and any(requisition_id(portal,str(r.get("url") or link))==requisition_id(portal,link) for r in rows)
                    diag["row_org"]=[str((r.get("hiringOrganization") or {}).get("name",""))[:100] for r in rows if isinstance(r.get("hiringOrganization"),dict)]
                    diag["active_status"]=[(r.get("active"),r.get("status")) for r in rows]
                    diag["fee_warning"]=any(FEE.search(str(r.get("description",""))) for r in rows)
                    diag["normalise_ok"]=any(bool(normalise(r,link,"PwC" if portal.startswith("pwc") else "EY" if portal=="ey_early_yello" else "KPMG",{host},now,"preview")) for r in rows)
                    diag["title_lengths"]=[len(clean(r.get("title"))) for r in rows]
                    diag["structured_title_match"]=any(clean(r.get("title")).casefold()==clean(title).casefold() for r in rows)
                    diag["employer_match"]=any("pwc" in str(r.get("hiringOrganization","")).casefold() or "pricewaterhousecoopers" in str(r.get("hiringOrganization","")).casefold() or "kpmg" in str(r.get("hiringOrganization","")).casefold() for r in rows)
                    result["detail_diagnostics"].append(diag)
                if j:
                    result["sample"].append({**{k:j[k] for k in ("title","company","date","geo","qualifications","ca_required","link")},"apply_visible":apply_visible})
                    if emit_jobs:
                        result.setdefault("jobs",[]).append(j)
            result["matches"]=len(result["sample"])
            result["window_verified"]=False
            if emit_jobs and result["details"]<result["candidates"]:
                result["coverage"]="bounded_partial"
            result["status"]="validated" if result["matches"] else ("no_verified_vacancy" if candidates else "no_candidate_links")
            if link_only and result.get("workday_links"):
                result["status"]="exact_apply_links_observed"
            if blocked:
                result["status"]="access_restricted"
                result["reason"]=blocked
        finally:
            if workday_reader:
                workday_reader.close()
            context.close()
    except (OSError,ValueError,RuntimeError,TypeError) as e:
        result.update(status="access_or_schema_error",error=type(e).__name__,http=getattr(e,"code",None))
    except Exception as e:
        result.update(status="browser_error",error=type(e).__name__,error_detail=str(e).splitlines()[0][:180] if str(e) else "")
    return result

def main():
    from playwright.sync_api import sync_playwright
    now=dt.datetime.now(dt.timezone.utc)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        restricted_hosts=set()
        for portal in (tuple(p for p in PILOTS if p in os.environ.get("BIG4_PILOT_PORTAL","").split(",")) or PILOTS):
            host=urlsplit(PORTALS[portal][1]).hostname
            if host in restricted_hosts:
                print("BROWSER_BIG4",json.dumps({"portal":portal,"status":"skipped_shared_host_restriction"}),flush=True)
                continue
            link_only=os.environ.get("PWC_LINK_ONLY")=="1" and portal=="pwc_india_public"
            report=probe(browser,portal,now,crosscheck_workday=link_only,link_only=link_only)
            print("BROWSER_BIG4",json.dumps(report,ensure_ascii=False),flush=True)
            if report["status"] in {"access_restricted","access_or_navigation_failed"} or report.get("http") in BLOCK_CODES or report.get("navigation_http") in BLOCK_CODES:
                restricted_hosts.add(host)
        browser.close()

if __name__=="__main__":
    main()
