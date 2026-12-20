"""Read-only, bounded national index audit independent of production filtering.

Counts ALL official index requisitions, including old/non-commerce roles.
An index census is not the same as a census of fresh eligible details.
"""
import datetime as dt
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from scripts import official_careers as oc
from scripts.professional_firms_preview import INDIA, JobRows
from scripts.delivery_rules import IST


class PageMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.country = False
        self.option = None
        self.india_option = None
        self.india_selected = False

    def handle_starttag(self, tag, raw):
        attrs = dict(raw)
        if tag == "select":
            self.country = attrs.get("name") == "optionsFacetsDD_country"
        if tag == "option" and self.country:
            self.option = [attrs.get("value", ""), "selected" in attrs, []]

    def handle_data(self, data):
        self.parts.append(data)
        if self.option:
            self.option[2].append(data)

    def handle_endtag(self, tag):
        if tag == "option" and self.option:
            value, selected, label = self.option
            if " ".join(" ".join(label).split()).casefold() == "india" and value:
                self.india_option, self.india_selected = value, selected
            self.option = None
        if tag == "select":
            self.country = False

    def counts(self):
        text = " ".join(" ".join(self.parts).split())
        m = re.search(r"Results\s+([\d,]+)\s*[-–—]\s*([\d,]+)\s+of\s+([\d,]+)\s+Page\s+(\d+)\s+of\s+(\d+)", text, re.I)
        return tuple(int(v.replace(",","")) for v in m.groups()) if m else None


def raw_rows(markup, url, firm):
    """No role, date or geography filter; audit what the index actually exposes."""
    parser = JobRows()
    parser.feed(markup)
    rows = {}
    for cells, links in parser.rows:
        for href, title in links:
            link = urljoin(url, href)
            key = oc.detail_id(link, firm)
            if not key or not title or len(cells) < 2:
                continue
            date = None
            if len(cells) >= 3:
                for fmt in ("%b %d, %Y","%d %b %Y","%m/%d/%y","%m/%d/%Y"):
                    try:
                        date = dt.datetime.strptime(cells[2], fmt).date().isoformat()
                        break
                    except ValueError:
                        pass
            rows[key] = (cells[1], date)
    return rows


def audit(board, now, budget=360, max_pages=250):
    firm = board["id"]
    name, host, _ = oc.OFFICIAL[firm]
    index = board["index"]
    deadline = time.monotonic() + budget
    r = dict(employer=firm, scope="national_search", status="partial", pages_checked=0,
             index_census_complete=False, fresh_eligible_census_complete=False,
             advertised_results=None, advertised_pages=None, rows_seen=0, visible_india_rows=0,
             unknown_location_rows=0, dated_rows=0, fresh_dated_rows=0, unknown_date_rows=0,
             duplicate_rows=0, count_drift=False, page_mismatch=False, date_order_descending=None,
             country_filter="not_observed", locations=[])
    seen = {}
    locations = set()
    date_order = []
    try:
        rules = oc.fetch("https://"+host+"/robots.txt",host,deadline)
        if not re.search(r"(?im)^\s*user-agent\s*:",rules):
            raise RuntimeError("robots unavailable")
        rp = RobotFileParser()
        rp.parse(rules.splitlines())
        delay = max(1.5, rp.crawl_delay(oc.UA) or rp.crawl_delay("*") or 0)
        def read(url):
            if not oc.permitted(rules,url):
                raise RuntimeError("robots disallowed")
            if time.monotonic()+delay+2 >= deadline:
                raise TimeoutError("scan budget reached")
            time.sleep(delay)
            return oc.fetch(url,host,deadline)
        first = read(index)
        meta = PageMetadata()
        meta.feed(first)
        # Probe only a country option actually offered by the public form. Keep
        # the configured national index as the comparison denominator.
        if firm == "ey" and meta.india_option:
            p = urlsplit(index)
            q = parse_qs(p.query,keep_blank_values=True)
            q.update(locationsearch=[""],optionsFacetsDD_country=[meta.india_option])
            url = p._replace(query=urlencode(q,doseq=True)).geturl()
            try:
                country_markup = read(url)
                country_meta = PageMetadata()
                country_meta.feed(country_markup)
                country_rows = raw_rows(country_markup,url,firm)
                r["country_filter"] = "selected_india" if country_meta.india_selected and country_rows else "not_confirmed"
                r["country_filter_counts"] = country_meta.counts()
                r["country_filter_sample"] = len(country_rows)
                r["country_filter_visible_india"] = sum(bool(INDIA.search(loc)) for loc,_ in country_rows.values())
            except (OSError, RuntimeError, ValueError) as exc:
                r["country_filter"] = "unavailable"
                r["country_filter_error"] = oc.error_fields(exc)
                if getattr(exc,"code",None) in (401,403,429):
                    raise
        for number in range(max_pages):
            target = oc.page_url(index,firm,number)
            markup = first if number==0 else read(target)
            metadata = PageMetadata()
            metadata.feed(markup)
            counts = metadata.counts()
            rows = raw_rows(markup,target,firm)
            if not rows or not counts:
                r["reason"] = "unrecognized_page_or_count"
                break
            start,end,total,page,pages = counts
            if page != number+1 or start != number*25+1 or end-start+1 != len(rows):
                r["page_mismatch"] = True
                r["reason"] = "page_or_row_count_mismatch"
                break
            if number==0:
                r.update(advertised_results=total,advertised_pages=pages)
            elif (total,pages)!=(r["advertised_results"],r["advertised_pages"]):
                r["count_drift"] = True
            r["pages_checked"] += 1
            r["duplicate_rows"] += len(set(rows)&set(seen))
            seen.update(rows)
            date_order.extend(date for _,date in rows.values())
            if number+1>=pages:
                r["reason"] = "advertised_last_page_reached"
                break
        else:
            r["reason"] = "page_budget"
    except (OSError,RuntimeError,ValueError) as exc:
        r.update(last_error=oc.error_fields(exc))
        r["reason"] = r["last_error"].get("reason") or "retrieval_failed"
        if getattr(exc,"code",None) in (401,403,429) or r["reason"]=="robots disallowed":
            r["status"] = "restricted"
        elif not seen and not isinstance(exc,TimeoutError):
            r["status"] = "error"
    today=now.astimezone(IST).date().isoformat()
    cutoff=(now.astimezone(IST).date()-dt.timedelta(days=7)).isoformat()
    for loc,date in seen.values():
        if INDIA.search(loc):
            r["visible_india_rows"] += 1
            locations.add(loc.split(",",1)[0].strip()[:80])
        else:
            r["unknown_location_rows"] += 1
        if date:
            r["dated_rows"] += 1
            if cutoff <= date <= today:
                r["fresh_dated_rows"] += 1
        else:
            r["unknown_date_rows"] += 1
    r["rows_seen"] = len(seen)
    r["locations"] = sorted(locations)
    if date_order and all(date_order):
        r["date_order_descending"] = all(a>=b for a,b in zip(date_order,date_order[1:]))
    r["index_census_complete"] = bool(r["advertised_results"] and
        r["pages_checked"]==r["advertised_pages"] and r["rows_seen"]==r["advertised_results"] and
        not (r["count_drift"] or r["page_mismatch"] or r["duplicate_rows"]))
    if r["index_census_complete"]:
        r["status"]="index_census_complete_details_unverified"
    return r


def run(boards, now, progress):
    # Audits execute after the existing collector. Never retry a restricted
    # host in the same workflow; only separate origin hosts may run concurrently.
    def one(b):
        h=progress.get(b["id"],{}).get("health",{})
        if not b.get("enabled",True):
            return dict(employer=b["id"],status="paused")
        if h.get("status") in ("error","restricted"):
            return dict(employer=b["id"],status="skipped_after_collection_failure")
        return audit(b,now)
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(one,[b for b in boards if b["id"] in ("ey","deloitte","deloitte_usi")]))
