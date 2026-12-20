"""Crowe India official careers preview. Never publishes or applies for jobs."""
import argparse
import datetime as dt
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from scripts.delivery_rules import IST, commerce_match, fresh
from scripts.official_careers import fetch, permitted, UA
from scripts.preview_jobs import timestamp
from scripts.structured_jobs import canonical_url, extract, normalise, locations
from scripts.employer_qualifications import classify
from collections import Counter
from scripts.visible_detail import visible_detail

HOST = "careers.crowe.com"
ATS = "crowe.wd12.myworkdayjobs.com"
INDEX = f"https://{HOST}/search-results"
EMPLOYER = "C3 India Delivery Centre LLP"
REQ = re.compile(r"R-\d+")
DETAIL = re.compile(r"/job/(?:R-(?P<id>\d+)|CROCROUSR(?P<phenom>\d+)EXTERNALENUS)/[A-Za-z0-9-]+/?")
APPLY = re.compile(r"/External_Careers/job/[^/]+/[^/]+_(R-\d+)(?:-\d+)?/apply/?")
CLOSED = re.compile(r"sorry,? (?:this|the) job (?:is no longer available|has expired)|position has been filled|job you are trying to apply for has been filled", re.I)


def text_key(value):
    return " ".join(str(value or "").casefold().split())


def application_reference(value, req):
    """Validate the official page's advertised ATS link, never visit /apply."""
    link = canonical_url(value, {ATS})
    if not link or urlsplit(link).query:
        return False
    matched = APPLY.fullmatch(urlsplit(link).path)
    return bool(matched and matched[1] == req)


def index_rows(markup, now):
    """Read only job cards embedded by the employer in the public HTML."""
    marker = re.search(r"\bphApp\.ddo\s*=\s*", markup)
    if not marker:
        raise ValueError("Crowe public job cards not found")
    data, _ = json.JSONDecoder().raw_decode(markup, marker.end())
    try:
        results = data["eagerLoadRefineSearch"]["data"]["jobs"]
    except (TypeError, KeyError):
        raise ValueError("Crowe public job card schema changed") from None
    if not isinstance(results, list):
        raise ValueError("Crowe public job cards are not a list")
    for row in results:
        if not isinstance(row, dict):
            continue
        req, title, posted = row.get("reqId"), row.get("title"), row.get("postedDate")
        if not (REQ.fullmatch(str(req)) and isinstance(title, str) and title.strip()
                and row.get("country") == "India"
                and text_key(row.get("companyName")) == text_key(EMPLOYER)
                and row.get("siteType") == "external"
                and isinstance(posted, str) and timestamp(posted)
                and fresh({"date": timestamp(posted).date().isoformat(), "posted_at": posted}, now)
                and application_reference(row.get("applyUrl"), req)):
            continue
        # The public employer cards supply the requisition and the ATS link, but
        # not a canonical deep link. A separately discovered official href in the
        # public sitemap is required before any detail request.
        yield req, {"title": title, "date": timestamp(posted).date(), "apply": row["applyUrl"]}


def sitemap_urls(markup):
    """Use only Crowe /job detail URLs; sitemap modification dates are ignored."""
    from xml.etree import ElementTree
    if re.search(r"<!DOCTYPE|<!ENTITY", markup, re.I):
        raise ValueError("unexpected XML declarations")
    root = ElementTree.fromstring(markup.lstrip())
    if root.tag not in {"urlset", "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset"}:
        raise ValueError("unexpected Crowe sitemap shape")
    for entry in root.findall("./{*}url/{*}loc"):
        page = canonical_url((entry.text or "").strip(), {HOST})
        if not page or urlsplit(page).query:
            continue
        m = DETAIL.fullmatch(urlsplit(page).path)
        if m:
            yield "R-" + (m["id"] or m["phenom"]), page


def detail_result(candidate, req, page, markup, now):
    safe = canonical_url(page, {HOST})
    match = DETAIL.fullmatch(urlsplit(safe).path) if safe else None
    if not match or urlsplit(safe).query or "R-" + (match["id"] or match["phenom"]) != req:
        return None, "detail_route_identity_mismatch"
    if CLOSED.search(visible_detail(markup).text):
        return None, "closed_visible"
    if not application_reference(candidate.get("apply"), req):
        return None, "index_apply_mismatch"
    # The live detail includes the same Workday application href as its index card.
    apply_links = set()
    for value in re.findall(r'"applyUrl"\s*:\s*("(?:\\.|[^"\\])*")', markup):
        try:
            apply_links.add(json.loads(value))
        except ValueError:
            continue
    if candidate["apply"] not in apply_links:
        return None, "detail_apply_mismatch"
    rows = extract(markup)
    if len(rows) != 1:
        return None, "missing_or_ambiguous_posting"
    row = rows[0]
    ident, org = row.get("identifier"), row.get("hiringOrganization")
    date = row.get("datePosted")
    if not (isinstance(ident, dict) and ident.get("value") == req and isinstance(org, dict)
            and text_key(org.get("name")) == text_key(EMPLOYER)
            and text_key(row.get("title")) == text_key(candidate.get("title"))):
        return None, "detail_identity_mismatch"
    card_date = candidate.get("date")
    if (not isinstance(date,str) or not timestamp(date) or not isinstance(card_date,dt.date)
            or not fresh({"posted_at":date},now)
            or not fresh({"posted_at":card_date.isoformat()},now)):
        return None, "detail_date_missing_or_outside_window"
    # The public index and canonical posting can use different posting dates.
    # Never prefer the newer date: both must meet freshness and the older
    # employer-published date determines expiry and the displayed posting date.
    conservative_date = min(timestamp(date).date(),card_date).isoformat()
    if not locations(row):
        return None, "detail_india_missing"
    if not classify(row.get("title"), row.get("description"))["qualifications"]:
        return None, "detail_qualification_missing"
    job = normalise(dict(row,datePosted=conservative_date), page, EMPLOYER, {HOST}, now, "Official Crowe careers (preview)")
    if not job or job["link"] != page or not commerce_match(job["title"], str(row.get("description") or "")):
        return None, "shared_gate_rejected"
    job.update(company="Crowe Capability Center India", source_board="crowe_india",
               source_job_id=req, legacy_key=job["key"], key="official:crowe_india:" + req,
               source_index_date=card_date.isoformat(), source_detail_date=date)
    return job, "verified"


def require_job(candidate, req, page, markup, now):
    return detail_result(candidate, req, page, markup, now)[0]


def run(now, *, pages=18, detail_limit=16, cursor=0):
    """Check bounded public pages; errors do not make jobs eligible to publish."""
    if not 1 <= pages <= 18 or not 1 <= detail_limit <= 16:
        raise ValueError("Crowe scan budget out of range")
    deadline = time.monotonic() + 155
    rules = fetch(f"https://{HOST}/robots.txt", HOST, deadline)
    if not re.search(r"(?im)^\s*user-agent\s*:", rules):
        raise RuntimeError("Crowe robots unavailable")
    from urllib.robotparser import RobotFileParser
    parser = RobotFileParser()
    parser.parse(rules.splitlines())
    delay = max(1.5, parser.crawl_delay(UA) or parser.crawl_delay("*") or 0)

    def read(url):
        if not permitted(rules, url):
            raise RuntimeError("Crowe URL disallowed by robots")
        for attempt in range(2):
            if time.monotonic() + delay + 1 >= deadline:
                raise TimeoutError("Crowe scan budget exhausted")
            time.sleep(delay)
            try:
                return fetch(url, HOST, deadline)
            except HTTPError as exc:
                if attempt or exc.code not in {500, 502, 503, 504}:
                    raise
            except URLError as exc:
                if attempt or not isinstance(exc.reason, TimeoutError):
                    raise
            except TimeoutError:
                if attempt:
                    raise

    links = dict(sitemap_urls(read(f"https://{HOST}/sitemap.xml")))
    candidates = {}
    ambiguous = set()
    for page_no in range(pages):
        index = INDEX if not page_no else f"{INDEX}?from={10*page_no}&s=1"
        for req, parsed in index_rows(read(index), now):
            if req in candidates and candidates[req] != parsed:
                ambiguous.add(req)
            candidates[req] = parsed
    found = []
    checked = 0
    outcomes = Counter()
    date_examples = []
    # Prioritize likely commerce titles within the same freshness window. Every
    # detail still must pass the existing explicit qualification/provenance gates.
    ordered = [(req,candidate) for req,candidate in sorted(candidates.items(), key=lambda pair: (commerce_match(pair[1]["title"]), pair[1]["date"]), reverse=True) if req not in ambiguous and req in links]
    cursor = max(0,int(cursor)) % len(ordered) if ordered else 0
    for req, candidate in ordered[cursor:]+ordered[:cursor]:
        if checked >= detail_limit:
            break
        checked += 1
        page = links[req]
        markup = read(page)
        job, reason = detail_result(candidate, req, page, markup, now)
        if reason == "detail_date_missing_or_outside_window" and len(date_examples)<5:
            rows=extract(markup)
            date=rows[0].get("datePosted") if len(rows)==1 else None
            date_examples.append({"requisition":req,"card_date":candidate["date"].isoformat(),"detail_date":str(date)[:80], "detail_parseable":bool(timestamp(date)), "detail_fresh":fresh({"posted_at":date},now)})
        outcomes[reason] += 1
        if job:
            found.append(job)
    return {"status": "preview_only", "pages_checked": pages, "recent_india_cards": len(candidates),
            "details_checked": checked,"next_cursor": (cursor+checked)%len(ordered) if ordered else 0, "outcomes": dict(outcomes), "date_examples":date_examples, "jobs": found}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pages", type=int, default=18)
    cli.add_argument("--detail-limit", type=int, default=16)
    args = cli.parse_args()
    print(json.dumps(run(dt.datetime.now(IST), pages=args.pages, detail_limit=args.detail_limit), indent=2))
