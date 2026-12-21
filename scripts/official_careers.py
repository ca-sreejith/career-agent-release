"""Official SAP career-index plus structured detail collection.

Bounded, read-only and fail-closed on robots/access/schema errors. Current
official index membership and the detail's original date must both agree.
"""
import datetime as dt
import re
import time
import hashlib
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from http.client import IncompleteRead
from urllib.parse import urlsplit,parse_qs,urlencode,urlunsplit,urljoin
from urllib.robotparser import RobotFileParser
from urllib.request import Request,build_opener,HTTPRedirectHandler
from scripts.professional_firms_preview import extract as index_rows
from scripts.structured_jobs import extract,extract_microdata,normalise,canonical_url
from scripts.delivery_rules import IST

UA="CareerAgent"
OFFICIAL={
    "deloitte_usi":("Deloitte US-India Offices","usijobs.deloitte.com","/en_US/careersUSI/JobDetail/"),
    "deloitte":("Deloitte","southasiacareers.deloitte.com","/job/"),
    "ey":("EY","careers.ey.com","/ey/job/"),
}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def fetch(url,host,deadline):
    if not canonical_url(url,{host}):
        raise ValueError("unapproved URL")
    remaining=deadline-time.monotonic()
    if remaining<1:
        raise TimeoutError("source time budget exhausted")
    req=Request(url,headers={"User-Agent":UA+"/0.8","Accept":"text/html,text/plain"})
    with build_opener(NoRedirect()).open(req,timeout=min(8,remaining)) as response:
        raw=response.read(2_000_001)
    if len(raw)>2_000_000:
        raise ValueError("response too large")
    return raw.decode("utf-8",errors="replace")

def permitted(rules,url):
    # RobotFileParser does not implement wildcard patterns. Treat matching
    # wildcard disallows conservatively, including directives for other bots.
    path=urlsplit(url).path
    for line in rules.splitlines():
        m=re.match(r"\s*Disallow:\s*(\S+)",line,re.I)
        if m and "*" in m.group(1):
            pattern=m.group(1).split("#",1)[0]
            expr=re.escape(pattern.rstrip("$")).replace(r"\*",".*")
            if re.match(expr+("$" if pattern.endswith("$") else ""),path):
                return False
    rp=RobotFileParser()
    rp.parse(rules.splitlines())
    return rp.can_fetch(UA,url)

def detail_id(url, firm):
    """Recognize only public employer requisition paths."""
    _, host, prefix = OFFICIAL[firm]
    page = canonical_url(url, {host})
    if not page or urlsplit(page).query:
        return None
    pattern = (r"/(?:en_US/)?careersUSI/JobDetail/[^/]+/([0-9]+)/?" if firm == "deloitte_usi"
               else re.escape(prefix)+r"[^/]+/([0-9]+)/?")
    m = re.fullmatch(pattern, urlsplit(page).path, re.I if firm == "deloitte_usi" else 0)
    return m.group(1) if m else None


def valid_detail(candidate,markup,firm,now):
    if re.search(r"(?i)\b(?:this (?:job|position|vacancy) (?:is no longer available|has been filled|is closed)|applications (?:are|have been) closed)\b",re.sub(r"<[^>]+>"," ",markup)):
        return None
    name,host,prefix=OFFICIAL[firm]
    page=canonical_url(candidate.get("url",""),{host})
    if not page or not detail_id(page, firm):
        return None
    if firm == "deloitte_usi":
        # USI has no reliable date on the search card. Require the employer's
        # own dated structured record and explicit URL on the linked page.
        for row in extract(markup):
            org = row.get("hiringOrganization")
            if not isinstance(org, dict) or not re.match(r"^Deloitte\b", str(org.get("name", "")), re.I):
                continue
            if not row.get("url") or not row.get("datePosted"):
                continue
            job = normalise(row, page, "Deloitte", {host}, now, "Official employer careers")
            if not job or job["link"].rstrip("/") != page.rstrip("/"):
                continue
            if " ".join(job["title"].casefold().split()) != " ".join(candidate["title"].casefold().split()):
                continue
            job.update(company=name, source_board=firm, legacy_key=job["key"], source_job_id=detail_id(page,firm), key="official:"+firm+":"+detail_id(page,firm))
            return job
        return None
    if not candidate.get("title") or (firm!="ey" and not candidate.get("date")):
        return None
    for row in extract(markup) or extract_microdata(markup,page,name,candidate.get("location","")):
        job=normalise(row,page,name,{host},now,"Official employer careers")
        if not job:
            continue
        if job["link"].rstrip("/")!=page.rstrip("/") or (candidate.get("date") and job["date"]!=candidate["date"]):
            continue
        # Structured title and index title should describe the same requisition.
        a=" ".join(job["title"].casefold().split())
        b=" ".join(candidate["title"].casefold().split())
        if a!=b:
            continue
        job.update(source_board=firm, legacy_key=job["key"], source_job_id=detail_id(page,firm), key="official:"+firm+":"+detail_id(page,firm))
        return job
    return None

def page_url(index, firm, number):
    if not number:
        return index
    p = urlsplit(index)
    if firm == "deloitte":
        return p._replace(path=p.path.rstrip("/") + f"/{25*number}/").geturl()
    query = parse_qs(p.query, keep_blank_values=True)
    query["startrow"] = [str(25*number)]
    return p._replace(query=urlencode(query, doseq=True)).geturl()


def index_redirect(url, location, firm):
    """Only follow known same-origin USI public search aliases, never an access denial."""
    if not location or firm != "deloitte_usi":
        return None
    _, host, _ = OFFICIAL[firm]
    target = canonical_url(urljoin(url, location), {host})
    if not target:
        return None
    p = urlsplit(target)
    if p.query or not re.fullmatch(r"/(?:en_US/)?careersUSI(?:/SearchJobs)?/?", p.path, re.I):
        return None
    return target


def error_fields(exc):
    # Avoid logging query strings, credentials or response bodies.
    fields = {"error": type(exc).__name__}
    if isinstance(exc, HTTPError):
        fields["http"] = exc.code
        loc = exc.headers.get("Location") if exc.headers else None
        if loc:
            p = urlsplit(urljoin(exc.url, loc))
            fields["redirect_to"] = (p.hostname or "") + p.path
    elif isinstance(exc, (RuntimeError, TimeoutError)) and str(exc) in {
        "robots unavailable", "robots disallowed", "scan budget reached",
        "no index available", "index redirect not approved", "source time budget exhausted",
    }:
        fields["reason"] = str(exc)
    return fields


def pagination_total(markup):
    # SAP commonly exposes a human-readable count; do not invent a last page.
    m = re.search(r"Page\s+(\d+)\s+of\s+(\d+)", re.sub(r"<[^>]*>", " ", markup), re.I)
    return int(m.group(2)) if m and int(m.group(2)) > 0 else None


def scan(board, now, memory, report, queued_keys=()):
    firm = board["id"]
    name, host, prefix = OFFICIAL[firm]
    # Different employers are independent hosts and can run concurrently.
    # Requests within each host remain serial, respecting the crawl delay.
    seconds = 45 if firm == "deloitte_usi" else int(board.get("window_seconds",100))
    deadline = time.monotonic() + seconds
    index_deadline = time.monotonic() + int(board.get("window_index_seconds",seconds*.38))
    report["stage"] = "robots"
    robots_url = "https://" + host + "/robots.txt"
    try:
        rules = fetch(robots_url, host, deadline)
    except HTTPError:
        raise
    except (URLError, TimeoutError, IncompleteRead):
        # One bounded retry for a transient network failure, never for a
        # rejected HTTP request or a robots policy that denies access.
        if time.monotonic()+4>=deadline:
            raise
        time.sleep(2)
        report["robots_transport_retry"]=True
        try:
            rules=fetch(robots_url,host,deadline)
        except IncompleteRead:
            raise OSError("incomplete robots response") from None
    if not re.search(r"(?im)^\s*user-agent\s*:", rules):
        raise RuntimeError("robots unavailable")
    rp = RobotFileParser()
    rp.parse(rules.splitlines())
    delay = max(1.5, rp.crawl_delay(UA) or rp.crawl_delay("*") or 0)

    def read(url, *, index=False):
        for _ in range(3):
            if not canonical_url(url, {host}) or not permitted(rules, url):
                raise RuntimeError("robots disallowed")
            end = min(deadline, index_deadline) if index else deadline
            if time.monotonic() + delay + 2 >= end:
                raise TimeoutError("scan budget reached")
            time.sleep(delay)
            try:
                return fetch(url, host, end), url
            except HTTPError as exc:
                if exc.code in (500,502,503,504) and _ == 0:
                    continue
                if not index or exc.code not in (301, 302, 307, 308):
                    raise
                target = index_redirect(url, exc.headers.get("Location") if exc.headers else None, firm)
                if not target or target == url:
                    raise
                report["index_redirects"] = report.get("index_redirects", 0) + 1
                url = target
            except (URLError, TimeoutError, IncompleteRead) as exc:
                if _ == 0 and time.monotonic()+delay+2<end:
                    continue
                if isinstance(exc,IncompleteRead):
                    raise OSError("incomplete employer response") from None
                raise
        raise RuntimeError("index redirect not approved")

    if board.get("recent_window") and firm in ("ey","deloitte"):
        from scripts.recent_official import scan_recent
        return scan_recent(board,now,memory,report,read,queued_keys)

    today = now.astimezone(IST).date()
    cutoff = (today - dt.timedelta(days=7)).isoformat()
    old = memory.get("ids", {})
    history = {k:v for k,v in old.items() if v.get("seen", "") >= cutoff and (not v.get("date") or v["date"] >= cutoff)}
    report["expired_unchecked"] = sum(not v.get("checked") for k,v in old.items() if k not in history)
    memory["ids"] = history
    indexes = [board["index"], *board.get("extra_indexes", [])]
    national_count = len(indexes)
    if firm == "ey":
        for city in board.get("rotation_locations", []):
            if city == "India":
                continue
            p = urlsplit(indexes[0])
            query = parse_qs(p.query, keep_blank_values=True)
            query["locationsearch"] = [city]
            indexes.append(p._replace(query=urlencode(query, doseq=True)).geturl())
    targets = [(i, 0) for i in range(national_count)]
    if len(indexes) > national_count:
        i = national_count + int(now.timestamp() // 7200) % (len(indexes)-national_count)
        targets.append((i, 0))

    cursors = memory.setdefault("pages", {})
    sweeps = memory.setdefault("page_sweeps", {})
    signatures = memory.setdefault("page_signatures", {})
    # Prioritize the oldest observed unverified vacancy's last-known page.
    # Current membership must still be confirmed; never deliver stored jobs alone.
    backlog = sorted((v for v in history.values() if not v.get("checked")),
                     key=lambda v: (v.get("retry", ""), v.get("first", "")))
    if backlog:
        b = backlog[0]
        targets.append((b["index"], b["page"]))
    if firm != "deloitte_usi":
        for i in dict.fromkeys(k for k, _ in targets):
            targets.append((i, max(1, cursors.get(str(i), 1))))
    current = {}
    report["stage"] = "index"
    report["planned_pages"] = len(set(targets))
    for i, number in dict.fromkeys(targets):
        if i >= len(indexes):
            continue
        url = page_url(indexes[i], firm, number)
        try:
            markup, actual = read(url, index=True)
        except TimeoutError as exc:
            report["limited"] = True
            report["limit_reason"] = "index_time"
            report["last_error"] = error_fields(exc)
            break
        except (OSError, RuntimeError, ValueError) as exc:
            report["errors"] += 1
            report["last_error"] = error_fields(exc)
            if getattr(exc, "code", None) in (401, 403, 429):
                raise
            continue
        report["pages"] += 1
        for entry in history.values():
            if (entry["index"], entry["page"]) == (i, number):
                entry["retry"] = now.isoformat()
        if firm == "deloitte_usi":
            from scripts.public_big4 import Anchors
            parser = Anchors()
            parser.feed(markup)
            rows = []
            for href, title in parser.links:
                link = canonical_url(urljoin(actual, href), {host})
                if link and title and detail_id(link, firm):
                    rows.append(dict(url=link, title=title, date=None))
        else:
            rows = index_rows(markup, actual, name, today, qualification_first=True)
        rows = [r for r in rows if detail_id(r["url"], firm) and
                (firm != "deloitte" or r.get("date"))]
        if firm != "deloitte_usi":
            total = pagination_total(markup)
            signature = hashlib.sha256("|".join(sorted({detail_id(r["url"], firm) for r in rows})).encode()).hexdigest()
            prev = signatures.get(str(i), {})
            # Persist reset only at an observed last page or an empty/repeated page.
            # An unrecognized layout/empty result is not proof of a complete sweep.
            last = total is not None and number+1 >= total
            repeated = number > 0 and signature == prev.get("signature")
            if last:
                sweeps[str(i)] = {"status":"end_observed", "at":now.isoformat(), "pages":total}
            if number and number == cursors.get(str(i), 1):
                if repeated or not rows:
                    # Advance instead of restarting on one stale/duplicate page: a
                    # later fresh row can exist if ordering is not chronological.
                    # If no total is exposed, stop at a repeated/empty index but
                    # report the unverified boundary rather than claiming coverage.
                    if total is None:
                        sweeps[str(i)] = {"status":"boundary_unverified", "at":now.isoformat()}
                        cursors[str(i)] = 1
                    else:
                        cursors[str(i)] = 1 if last else number+1
                else:
                    cursors[str(i)] = 1 if last else number+1
            if number:
                signatures[str(i)] = {"signature":signature, "page":number}
        for row in rows:
            key = detail_id(row["url"], firm)
            if key in current:
                continue
            current[key] = row
            entry = history.setdefault(key, {"first":now.isoformat()})
            entry.update(seen=today.isoformat(), index=i, page=number, last_seen=now.isoformat(), date=row.get("date"))
    if not report["pages"]:
        raise RuntimeError("no index available")
    report["candidates"] = len(current)
    report["known_candidates"] = len(history)
    report["stage"] = "details"
    # Newest + oldest outstanding IDs, with occasional re-verification of checked jobs.
    pending = [k for k in current if not history[k].get("checked")]
    oldest = sorted(pending, key=lambda k:history[k]["first"])
    newest = sorted(pending, key=lambda k:current[k].get("date") or today.isoformat(), reverse=True)
    order = list(dict.fromkeys(k for pair in zip(newest, oldest) for k in pair))
    repeats = sorted((k for k in current if history[k].get("checked")), key=lambda k:(history[k].get("delivery_key") not in queued_keys, history[k]["checked"]))
    for pos, key in enumerate(repeats):
        order.insert(8 + pos*9, key)
    jobs = []
    cap = 20 if firm == "deloitte_usi" else int(board.get("detail_limit", 40))
    if len(order) > cap:
        report["limited"] = True
        report["limit_reason"] = "detail_cap"
    for key in order[:cap]:
        row = current[key]
        try:
            markup, _ = read(row["url"])
            job = valid_detail(row, markup, firm, now)
        except TimeoutError as exc:
            report["limited"] = True
            report["limit_reason"] = "detail_time"
            report["last_error"] = error_fields(exc)
            break
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError) as exc:
            report["errors"] += 1
            report["last_error"] = error_fields(exc)
            if getattr(exc, "code", None) in (401,403,429):
                break
            continue
        report["checked"] += 1
        history[key]["checked"] = now.isoformat()
        history[key]["result"] = "verified" if job else "not_verified_or_ineligible"
        if job:
            jobs.append(job)
            history[key]["delivery_key"] = job["key"]
        else:
            report["rejected"] += 1
    report["pending"] = sum(not v.get("checked") for v in history.values())
    report["not_reobserved_pending"] = sum(not v.get("checked") and k not in current for k,v in history.items())
    report["stage"] = "finished"
    # Even a successful bounded scan must not claim national completeness.
    report["coverage"] = "bounded_unverified"
    return jobs


def collect(now, boards, progress=None, queued_keys=()):
    if progress is None:
        progress = {}
    def one(board):
        firm = board["id"]
        memory = progress.setdefault(firm, {})
        previous = memory.get("health", {})
        report = dict(last_attempt=now.isoformat(), pages=0, checked=0, errors=0, matches=0, rejected=0)
        memory["health"] = report
        # Respect observed access restrictions per employer, independent of others.
        retry = previous.get("retry_after")
        if retry and now < dt.datetime.fromisoformat(retry):
            report.update(status="restricted", cooldown=True, retry_after=retry, last_error=previous.get("last_error"),
                          consecutive_failures=previous.get("consecutive_failures", 1))
            return firm, [], report
        try:
            jobs = scan(board, now, memory, report, queued_keys)
            report["matches"] = len(jobs)
            report["status"] = "partial" if report["errors"] or report.get("limited") or report.get("pending") or (board.get("recent_window") and not report.get("window_verified")) else (
                "ok" if report["candidates"] else "no_candidates")
        except (OSError, ValueError, RuntimeError, TypeError, AttributeError, KeyError) as exc:
            jobs = []
            report.update(status="error", **error_fields(exc))
        err = report.get("last_error", {})
        code = report.get("http") or err.get("http")
        if code in (401,403,429) or report.get("reason")=="robots disallowed" or err.get("reason")=="robots disallowed":
            report.update(status="restricted", retry_after=(now+dt.timedelta(hours=24)).isoformat())
        report["consecutive_failures"] = (previous.get("consecutive_failures",0)+1
                                           if report["status"] in ("error","restricted") else 0)
        return firm, jobs, report
    found = {}
    eligible = [b for b in boards if b["id"] in OFFICIAL and b.get("enabled", True)]
    # Only different hosts run in parallel. Duplicate host configs remain sequential.
    if len({OFFICIAL[b["id"]][1] for b in eligible}) == len(eligible):
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(one, eligible))
    else:
        results = [one(b) for b in eligible]
    for firm, jobs, report in results:
        found.update((job["key"], job) for job in jobs)
        print(f"Official {firm}: {report}")
    if eligible and all(report["status"] in ("error","restricted") for _,_,report in results):
        raise RuntimeError("All official employer collections failed")
    return list(found.values())
