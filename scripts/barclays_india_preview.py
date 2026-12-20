"""Bounded public Barclays India career preview, with no Telegram or writes."""
import argparse
import datetime as dt
from html.parser import HTMLParser
import json
import re
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from scripts.delivery_rules import commerce_match, IST
from scripts.official_careers import UA, fetch, permitted
from scripts.preview_jobs import clean
from scripts.structured_jobs import canonical_url, extract, normalise

HOST = "search.jobs.barclays"
APPLY_HOST = "barclays.wd3.myworkdayjobs.com"
ORIGIN = "https://" + HOST
INDEX = ORIGIN + "/search-jobs/India"
FINANCE_INDEX = ORIGIN + "/employment/india-finance-jobs/13015/44687/1269750/2/1"
JOB = re.compile(r"^/(?:en/)?job/[\w%-]+/[\w%-]+/13015/(\d+)/?$")
PAGING = re.compile(r"^/search-jobs/India&p=([1-9][0-9]*)$")
REQ = re.compile(r"JR-\d+", re.I)
RELEVANCE = re.compile(r"\b(?:accounting|audit|banker|banking|finance|financial|treasury|regulatory|tax|credit|compliance|risk|settlements?|payables?|receivables?|billing|invoice|payments?|reconciliation|product control)\b", re.I)


def first_party(url):
    result = canonical_url(url, {HOST})
    return result if result and not urlsplit(result).query else ""


def job_id(url):
    match = JOB.fullmatch(urlsplit(first_party(url)).path)
    return match.group(1) if match else ""


class Board(HTMLParser):
    """Only reads the employer's search-results cards, not recommendations."""
    def __init__(self, base=INDEX):
        super().__init__()
        self.base = base
        self.scope = 0
        self.card = None
        self.depth = 0
        self.kind = None
        self.rows = []
        self.next = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag == "a" and "next" in cls and "disabled" not in cls and not self.next:
            self.next = first_party(urljoin(self.base, a.get("href") or ""))
        if tag == "section" and a.get("id") == "search-results-list":
            self.scope = 1
        if not self.scope:
            return
        if tag == "div" and "list-item--card" in cls and not self.depth:
            self.card = {"title": "", "date": "", "location": "", "url": ""}
            self.depth = 1
            return
        if not self.depth:
            return
        if tag == "div":
            self.depth += 1
            if "job-location" in cls:
                self.kind = "location"
            if "job-date" in cls:
                self.kind = "date"
        if tag == "a" and "job-title--link" in cls:
            link = first_party(urljoin(self.base, a.get("href") or ""))
            if job_id(link) and job_id(link) == a.get("data-job-id"):
                self.card["url"] = link
                self.kind = "title"

    def handle_data(self, text):
        if self.depth and self.kind:
            self.card[self.kind] += text

    def handle_endtag(self, tag):
        if tag == "section":
            self.scope = 0
        if not self.depth:
            return
        if tag == "a" and self.kind == "title":
            self.kind = None
        if tag == "div":
            self.depth -= 1
            self.kind = None
            if not self.depth and self.card["url"]:
                self.rows.append({k: clean(v) for k, v in self.card.items()})


class Apply(HTMLParser):
    def __init__(self, posting_id, requisition):
        super().__init__()
        self.posting_id = posting_id
        self.requisition = requisition.casefold()
        self.available = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if (tag != "a" or a.get("data-selector-name") != "job-apply-link"
                or a.get("data-job-id") != self.posting_id
                or "disabled" in a or "hidden" in a
                or a.get("aria-disabled") == "true" or a.get("aria-hidden") == "true"):
            return
        url = canonical_url(a.get("href") or "", {APPLY_HOST})
        path = urlsplit(url).path
        if (path.startswith("/External_Career_Site_Barclays/job/") and
                path.casefold().rstrip("/").endswith("_" + self.requisition + "/apply")):
            self.available = True


def detail_result(card, markup, now):
    url = card["url"]
    outcome = "no_structured_posting"
    for row in extract(markup):
        outcome = "posting_identity_mismatch"
        row_url = first_party(row.get("url", ""))
        if not job_id(url) or job_id(url) != job_id(row_url):
            continue
        if clean(row.get("title")).casefold() != card["title"].casefold():
            continue
        org = row.get("hiringOrganization")
        if not isinstance(org, dict) or org.get("name") != "Barclays":
            continue
        identifier = row.get("identifier")
        req = identifier.get("value") if isinstance(identifier, dict) else ""
        if not isinstance(req, str) or not REQ.fullmatch(req):
            continue
        outcome = "missing_matching_apply"
        apply = Apply(job_id(url), req)
        apply.feed(markup)
        if not apply.available:
            continue
        outcome = "date_location_or_qualification_rejected"
        job = normalise(dict(row,url=url), url, "Barclays", {HOST}, now, "Barclays India preview")
        if job and commerce_match(job["title"], extra=bool(RELEVANCE.search(job["title"]))):
            return {**job, "legacy_key": job["key"], "key": "barclays:" + req.casefold(), "requisition_id": req}, "verified"
    return None, outcome


def parse_detail(card, markup, now):
    return detail_result(card, markup, now)[0]


def recent_hint(raw, now):
    """Day/month card display is only a request-budget hint, never date evidence."""
    for age in range(8):
        day = now.astimezone(IST).date() - dt.timedelta(days=age)
        if raw.casefold() in {day.strftime("%d %b").casefold(), f"{day.day} {day.strftime('%b')}".casefold()}:
            return True
    return False


def preview(now, pages=2, checks=6, *, finance=False):
    deadline = time.monotonic() + 55
    robots = fetch(ORIGIN + "/robots.txt", HOST, deadline)
    if not re.search(r"(?im)^\s*user-agent\s*:", robots):
        raise RuntimeError("robots_unknown")
    rules = RobotFileParser()
    rules.parse(robots.splitlines())
    delay = max(2, rules.crawl_delay(UA) or rules.crawl_delay("*") or 0)
    seen = set()

    def read(url):
        if not first_party(url) or not permitted(robots, url):
            raise RuntimeError("robots_disallowed")
        if time.monotonic() + delay + 2 >= deadline:
            raise TimeoutError("request_budget")
        time.sleep(delay)
        return fetch(url, HOST, deadline)

    current = FINANCE_INDEX if finance else INDEX
    cards = []
    pages_read = 0
    for p in range(1, pages + 1):
        b = Board(current)
        b.feed(read(current))
        pages_read += 1
        cards.extend(b.rows)
        # Category index is a public finance feed. Follow only a
        # same-category page if the portal advertises an exact next path.
        next_path = urlsplit(b.next).path
        category_next = finance and re.fullmatch(r"/employment/india-finance-jobs/13015/44687/1269750/2/[1-9][0-9]*", next_path)
        if not b.next or not (category_next if finance else PAGING.fullmatch(next_path)) or b.next == current:
            break
        current = b.next
    jobs = {}
    checked = 0
    outcomes = {}
    for card in cards:
        if checked >= checks or time.monotonic() + delay + 3 >= deadline:
            break
        ident = job_id(card["url"])
        if (ident in seen or not re.search(r"\bIndia\b", card["location"], re.I)
                or not (finance or RELEVANCE.search(card["title"])) or not recent_hint(card["date"], now)):
            continue
        seen.add(ident)
        checked += 1
        job, reason = detail_result(card, read(card["url"]), now)
        outcomes[reason] = outcomes.get(reason, 0) + 1
        if job:
            jobs[job["key"]] = job
    return {"index": "india_finance_category" if finance else "india_general", "pages": pages_read, "cards": len(cards), "checked": checked, "outcomes": outcomes, "jobs": list(jobs.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, choices=range(1, 4), default=2)
    parser.add_argument("--checks", type=int, choices=range(1, 9), default=6)
    parser.add_argument("--finance", action="store_true")
    args = parser.parse_args()
    try:
        output = preview(dt.datetime.now(dt.timezone.utc), args.pages, args.checks, finance=args.finance)
    except (OSError, RuntimeError, ValueError) as exc:
        print(json.dumps({"source": "barclays_india_preview", "status": "unverified",
                          "error": type(exc).__name__, "http_status": getattr(exc, "code", None), "jobs": []}))
        return 1
    print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
