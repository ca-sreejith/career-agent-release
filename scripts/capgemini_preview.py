"""Capgemini India careers preview. No Telegram, approval, or state writes."""
import datetime as dt
import json
import re
import time
from urllib.error import HTTPError
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, unquote
from urllib.robotparser import RobotFileParser

from scripts.official_careers import UA, fetch, permitted
from scripts.preview_jobs import clean
from scripts.public_big4 import Anchors
from scripts.structured_jobs import canonical_url, extract, extract_microdata, normalise, locations
from scripts.employer_qualifications import classify
from scripts.delivery_rules import fresh
from scripts.youth4work import FEE
from scripts.visible_detail import visible_detail, labelled
from scripts.browser_big4 import exact_date
from scripts.preview_jobs import timestamp
from xml.etree import ElementTree as ET

BOARD = "capgemini_india"
EMPLOYER = "Capgemini"
HOST = "careers.capgemini.com"
BASE = "https://" + HOST
CAREERS_EVIDENCE = "https://www.capgemini.com/in-en/careers/join-capgemini/job-search/"
TERMS = ("accounts payable", "accounting", "finance", "audit", "record to analyze", "tax", "corporate tax", "financial planning")
JOB_PATH = re.compile(r"/job/[^/]+/([0-9]+)/?")
COMMERCE = re.compile(r"\b(?:finance|financial|account(?:ing|ant|s)?|audit(?:or|ing)?|tax|treasury|payroll|controller|record to (?:report|analy[sz]e))\b", re.I)
NAME = re.compile(r"Capgemini(?: India| Technology Services India(?: Limited)?| Business Services(?: India)?)?", re.I)
CLOSED = re.compile(r"(?i)\b(?:this (?:job|position) (?:is no longer available|has expired|is closed|has been filled)|job (?:not found|no longer available))\b")
CHALLENGE = re.compile(r"(?i)<title[^>]*>\s*(?:access denied|just a moment|verify (?:that )?you are human|security check|captcha)\b")


def index_for(term):
    if term not in TERMS:
        raise ValueError("unsupported search term")
    return BASE + "/search/?" + urlencode({"q": '"' + term + '"', "locationsearch": "India"})


def canonical_job(url):
    page = canonical_url(url, {HOST})
    if not page:
        return None
    m = JOB_PATH.fullmatch(urlsplit(page).path)
    if not m:
        return None
    return BASE + urlsplit(page).path.rstrip("/") + "/", m.group(1)


def links(markup):
    p = Anchors()
    p.feed(markup)
    return p.links


def index_jobs(markup, index):
    """Only current public index job links with India scope provided by detail."""
    candidates = {}
    for href, title in links(markup):
        hit = canonical_job(urljoin(index, href))
        if hit and COMMERCE.search(title):
            candidates.setdefault(hit[1], {"id": hit[1], "url": hit[0], "title": title})
    return list(candidates.values())


class ApplyAnchors(HTMLParser):
    """Read employer-provided Apply links; reject explicitly hidden/disabled links."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            a = dict(attrs)
            self.current = (a, [])
    def handle_data(self, value):
        if self.current:
            self.current[1].append(value)
    def handle_endtag(self, tag):
        if tag == "a" and self.current:
            a, parts = self.current
            classes = set((a.get("class") or "").casefold().split())
            if not ("disabled" in a or "hidden" in a or a.get("aria-disabled") == "true"
                    or a.get("aria-hidden") == "true" or "disabled" in classes
                    or "display:none" in re.sub(r"\s+", "", (a.get("style") or "").casefold())):
                self.links.append((a.get("href") or "", " ".join(parts)))
            self.current = None


def active_apply(page, markup):
    """Observe a posting-specific application link without requesting it."""
    identity = canonical_job(page)
    if not identity or identity[0] != page:
        return False
    path, requisition = urlsplit(page).path.rstrip("/"), identity[1]
    parser = ApplyAnchors()
    parser.feed(markup)
    for href, title in parser.links:
        if not re.fullmatch(r"apply(?: now| for this job)?(?:\s*»)?", clean(title), re.I):
            continue
        absolute = urljoin(page, href)
        if not canonical_url(absolute, {HOST}):
            continue
        target = urlsplit(absolute)
        if target.path.rstrip("/") == path + "/apply" and not target.fragment and not target.query:
            return True
        # The public detail exposes this exact requisition in its Apply anchor.
        # Its target is observation only: robots disallows /talentcommunity/.
        if (target.path.rstrip("/") == f"/talentcommunity/apply/{requisition}" and not target.fragment
                and parse_qs(target.query, keep_blank_values=True) == {"locale":["en_GB"]}):
            return True
    return False


def visible_posting(page, markup):
    """Fallback for SAP career templates without complete JobPosting metadata."""
    view = visible_detail(markup)
    titles = set(view.headings)
    posted = labelled(view.text, "Posted on")
    brands = labelled(view.text, "Brand")
    places = labelled(view.text, "Location")
    if len(titles) != 1 or len(posted) != 1 or len(brands) != 1 or not NAME.fullmatch(brands[0]):
        return []
    date = exact_date(posted[0])
    if not date and timestamp(posted[0]):
        date = timestamp(posted[0]).date().isoformat()
    if not date or len(places) != 1:
        return []
    geo = re.fullmatch(r"(.+?),\s*(?:IN|India)", places[0], re.I)
    if not geo:
        return []
    title = next(iter(titles))
    # Restrict qualification extraction to the actual job description, ending
    # at the structured posting metadata (no corporate footer/global nav).
    lines = view.text.splitlines()
    try:
        start = lines.index(title) + 1
    except ValueError:
        return []
    end = next((i for i in range(start, len(lines)) if re.match(r"(?i)^(?:Ref\. code|Posted on|Brand|Location)\s*:",lines[i])), None)
    if end is None or end <= start:
        return []
    description = "\n".join(lines[start:end])
    return [{"@type":"JobPosting","url":page,"title":title,"datePosted":date,
             "hiringOrganization":{"name":brands[0]},
             "jobLocation":{"address":{"addressCountry":"IN","addressLocality":geo[1]}},
             "description":description}]


def sitemap_candidates(markup):
    """Parse actual employer sitemap members; lastmod only prioritizes discovery."""
    if re.search(r"<!DOCTYPE|<!ENTITY", markup, re.I):
        raise ValueError("unexpected sitemap declaration")
    root = ET.fromstring(markup.lstrip())
    kind = root.tag.rsplit("}", 1)[-1]
    if kind not in {"urlset", "sitemapindex"}:
        raise ValueError("unexpected sitemap schema")
    values = []
    for entry in root:
        url = (entry.findtext("{*}loc") or "").strip()
        if kind == "sitemapindex":
            if canonical_url(url,{HOST}) == url and urlsplit(url).path.endswith(".xml") and not urlsplit(url).query:
                values.append(url)
            continue
        hit = canonical_job(url)
        if not hit or not COMMERCE.search(unquote(urlsplit(hit[0]).path).replace("-", " ")):
            continue
        hint = timestamp(entry.findtext("{*}lastmod",""))
        values.append((hint or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
                       {"url":hit[0],"id":hit[1],"title":"","sitemap":True}))
    if kind == "sitemapindex":
        return kind, sorted(set(values), key=lambda u: ("job" not in u.casefold(), u))
    india_hint = re.compile(r"\b(?:bangalore|bengaluru|kolkata|gurgaon|gurugram|noida|pune|mumbai|hyderabad|chennai|kochi|delhi|coimbatore|gandhinagar|india)\b",re.I)
    return kind, [v for _, v in sorted(values,key=lambda pair:(bool(india_hint.search(unquote(pair[1]["url"]).replace("-"," "))),pair[0]),reverse=True)]


def verify(candidate, markup, now):
    page = candidate["url"]
    identity = canonical_job(page)
    if CLOSED.search(visible_detail(markup).text):
        return None, "closed_or_filled"
    if identity != (page, candidate["id"]) or not active_apply(page, markup):
        return None, "no_current_apply_link"
    rows = extract(markup) or extract_microdata(markup, page, EMPLOYER) or visible_posting(page, markup)
    if len(rows) != 1:
        return None, "missing_or_ambiguous_job_evidence"
    row = rows[0]
    official_url = urljoin(page, str(row.get("url") or page))
    org = row.get("hiringOrganization")
    if (canonical_job(official_url) != identity or not isinstance(org, dict)
            or not NAME.fullmatch(clean(org.get("name")))
            or (candidate.get("sitemap") and not COMMERCE.search(clean(row.get("title"))))
            or (not candidate.get("sitemap") and clean(row.get("title")).casefold() != clean(candidate["title"]).casefold())):
        return None, "identity_mismatch"
    job = normalise(dict(row, url=page), page, EMPLOYER, {HOST}, now, "Official Capgemini careers preview")
    if not job:
        if not locations(row):
            return None, "india_location_unverified"
        if not fresh({"posted_at":row.get("datePosted"),"expires_at":row.get("validThrough")},now):
            return None, "original_date_stale_or_invalid"
        if not classify(row.get("title"),str(row.get("description") or "")+"\nQualifications: "+str(row.get("qualifications") or ""))["qualifications"]:
            return None, "explicit_qualification_unverified"
        return None, "other_shared_gate_rejection"
    job.update(source_board=BOARD, source_job_id=candidate["id"], key=f"official:{BOARD}:{candidate['id']}")
    return job, "verified"


def run(now, term, *, limit=4, budget=85, control=None, use_sitemap=False, sitemap_only=False, sitemap_offset=0, sitemap_limit=4):
    """Read a bounded official index or rotating sitemap batch and validate live details."""
    report = {"term": term, "board": BOARD, "status": "unknown", "candidates": 0, "checked": 0, "jobs": [],
              "outcomes": {}, "window_verified": False}
    deadline = time.monotonic() + min(85, budget)
    try:
        robots = fetch(BASE + "/robots.txt", HOST, deadline)
        if not re.search(r"(?im)^\s*user-agent\s*:", robots):
            raise ValueError("unrecognized robots response")
        parser = RobotFileParser()
        parser.parse(robots.splitlines())
        delay = max(2, parser.crawl_delay(UA) or parser.crawl_delay("*") or 0)

        def read(url):
            if not permitted(robots, url):
                raise PermissionError("robots disallowed")
            if time.monotonic() + delay + 2 >= deadline:
                raise TimeoutError("insufficient preview time")
            time.sleep(delay)
            markup = fetch(url, HOST, deadline)
            if CHALLENGE.search(markup):
                raise PermissionError("access challenge")
            return markup

        index = index_for(term)
        candidates = [] if sitemap_only else index_jobs(read(index), index)
        report["candidates"] = len(candidates)
        for candidate in candidates[:max(0, min(4, limit))]:
            job, status = verify(candidate, read(candidate["url"]), now)
            report["checked"] += 1
            report["outcomes"][status] = report["outcomes"].get(status, 0) + 1
            if job:
                report["jobs"].append(job)
        # A known official detail is an independent positive control for the
        # parser, never a vacancy feed or a reason to skip index membership.
        if (use_sitemap or sitemap_only) and not report["jobs"]:
            # Sitemap membership is discovery, never a freshness/availability
            # signal by itself. Re-check original posting and exact Apply.
            locations = re.findall(r"(?im)^\s*Sitemap:\s*(https://\S+)\s*$", robots)
            root = next((u for u in locations if canonical_url(u,{HOST}) == u), BASE+"/sitemap.xml")
            if permitted(robots, root):
                try:
                    kind, entries = sitemap_candidates(read(root))
                    if kind == "sitemapindex":
                        candidate_sets = []
                        for child in entries[:2]:
                            if permitted(robots, child):
                                child_kind, child_entries = sitemap_candidates(read(child))
                                if child_kind == "urlset":
                                    candidate_sets.extend(child_entries)
                        entries = candidate_sets
                    known = {x["id"] for x in candidates}
                    extra = list({x["id"]:x for x in entries if isinstance(x,dict) and x["id"] not in known}.values())
                    report["sitemap_candidates"] = len(extra)
                    if control:
                        control_hit=canonical_job(control[0])
                        if control_hit:
                            report["control_sitemap_member"] = any(x["id"]==control_hit[1] for x in extra)
                            extra.sort(key=lambda x:x["id"]!=control_hit[1])
                    offset = int(sitemap_offset) % len(extra) if extra else 0
                    rotated = extra[offset:] + extra[:offset]
                    report["sitemap_next_offset"] = offset
                    for candidate in rotated[:max(0, min(12, sitemap_limit))]:
                        if time.monotonic() + delay + 12 >= deadline:
                            break
                        job, reason = verify(candidate, read(candidate["url"]), now)
                        report["checked"] += 1
                        report["sitemap_next_offset"] = (report["sitemap_next_offset"] + 1) % len(extra)
                        report["outcomes"][reason] = report["outcomes"].get(reason,0) + 1
                        if job:
                            report["jobs"].append(job)
                except (ET.ParseError, ValueError) as e:
                    report["sitemap_status"] = type(e).__name__
                except HTTPError as e:
                    if e.code in (401,403,429):
                        raise
                    report["sitemap_status"] = "http_" + str(e.code)
        if control and not report["jobs"]:
            url, title = control
            hit = canonical_job(url)
            if not hit or hit[0] != url or not COMMERCE.search(title):
                raise ValueError("invalid diagnostic control")
            if hit[1] not in {p["id"] for p in candidates}:
                job, reason = verify({"url": url, "title": title, "id": hit[1]}, read(url), now)
                report["control"] = {"requisition": hit[1], "status": reason, "index_member": False, "publish": False}
        report["status"] = "verified_sample" if report["jobs"] else "no_verified_sample"
    except (PermissionError, HTTPError) as exc:
        report.update(status="policy_or_http_failure", http=getattr(exc, "code", None), jobs=[])
    except TimeoutError:
        report.update(status="partial_time_budget")
    except (OSError, ValueError, TypeError) as exc:
        report.update(status="transport_or_schema_failure", error=type(exc).__name__, jobs=[])
    return report


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--term", choices=TERMS, default="accounts payable")
    cli.add_argument("--use-sitemap", action="store_true")
    cli.add_argument("--control-url")
    cli.add_argument("--control-title")
    args = cli.parse_args()
    if bool(args.control_url) != bool(args.control_title):
        cli.error("control requires the official URL and observed title")
    control = (args.control_url, args.control_title) if args.control_url else None
    print("CAPGEMINI_PREVIEW", json.dumps(run(dt.datetime.now(dt.timezone.utc), args.term, control=control, use_sitemap=args.use_sitemap), ensure_ascii=False))
