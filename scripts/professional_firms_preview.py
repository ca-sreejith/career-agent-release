"""Read-only professional firm discovery. Never sends or publishes messages."""
import datetime as dt
import json
import re
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, parse_qs, urlencode, urlunsplit
import time
from urllib.robotparser import RobotFileParser
from urllib.request import Request, urlopen

UA = "CareerAgent"
REGISTRY = Path("config/professional_firms.json")
ROLE = re.compile(r"\b(?:audit\w*|assurance|account\w*|tax\w*|finance|financial|valuation\w*|treasury|risk advisory|consulting|consultant|advisory|due diligence|transaction\w*|m&a|transfer pricing|articleship|industrial training|payroll|commerce|compliance)\b",re.I)
TECH = re.compile(r"\b(?:software engineer|developer|programmer|solution architect|data engineer|cyber security|sap basis|fullstack|devops)\b",re.I)
INDIA = re.compile(r"(?:\bIndia\b|,\s*IN(?=\s*(?:,|\+\s*\d+\s*more\b|$)))",re.I)

class JobRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.cells = None
        self.cell = None
        self.links = []
        self.anchor = None
    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells, self.links = [], []
        elif tag in ("td","th") and self.cells is not None:
            self.cell = []
        elif tag == "a" and self.cell is not None:
            self.anchor = (dict(attrs).get("href",""), [])
    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        if self.anchor is not None:
            self.anchor[1].append(data)
    def handle_endtag(self, tag):
        if tag == "a" and self.anchor is not None:
            self.links.append((self.anchor[0], " ".join(" ".join(self.anchor[1]).split())))
            self.anchor = None
        elif tag in ("td","th") and self.cell is not None and self.cells is not None:
            self.cells.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.cells is not None:
            self.rows.append((self.cells,self.links))
            self.cells, self.cell, self.anchor = None,None,None

def extract(body, page, firm, today, qualification_first=False, national_scope=False):
    parser = JobRows()
    parser.feed(body)
    host = urlsplit(page).hostname
    found = {}
    for cells, links in parser.rows:
        if len(cells) < 2 or (not national_scope and not INDIA.search(cells[1])):
            continue
        for href,title in links:
            link = urljoin(page,href)
            u = urlsplit(link)
            if u.scheme != "https" or u.hostname != host or u.username or u.password:
                continue
            if not re.search(r"/(?:ey/)?job/[^/]+/\d+/?$",u.path):
                continue
            if not title or (not qualification_first and (not ROLE.search(title) or TECH.search(title))):
                continue
            if re.search(r"\b(?:talent pool|expression of interest)\b", title, re.I):
                continue
            listed = None
            if len(cells) >= 3:
                for fmt in ("%b %d, %Y","%d %b %Y","%m/%d/%y","%m/%d/%Y"):
                    try:
                        listed = dt.datetime.strptime(cells[2],fmt).date()
                        break
                    except ValueError:
                        pass
            if listed and not today-dt.timedelta(days=7) <= listed <= today:
                continue
            found[link] = {"company":firm, "title":title[:200], "location":cells[1][:160],
                           "url":link,"date":listed.isoformat() if listed else None,
                           "date_label":"Posted" if listed else "Unknown",
                           "status":"candidate_only", "salary":"Not verified",
                           "eligibility":"Check official listing"}
    return list(found.values())

class CareerLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.anchor = None
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.anchor = (dict(attrs).get("href",""),[])
    def handle_data(self,data):
        if self.anchor is not None:
            self.anchor[1].append(data)
    def handle_endtag(self,tag):
        if tag == "a" and self.anchor is not None:
            self.links.append((self.anchor[0]," ".join(" ".join(self.anchor[1]).split())))
            self.anchor = None

def extract_nexdigm(body, page, firm, today):
    """Candidate index only. Detail-page location, date and CA eligibility are unverified."""
    parser = CareerLinks()
    parser.feed(body)
    host = urlsplit(page).hostname
    found = {}
    for href,title in parser.links:
        link = urljoin(page,href)
        u = urlsplit(link)
        if u.scheme != "https" or u.hostname != host or u.username or u.password:
            continue
        if u.path.rstrip("/") != "/career-details" or not re.fullmatch(r"id=[A-Za-z0-9_-]{5,80}",u.query):
            continue
        if not ROLE.search(title) or TECH.search(title):
            continue
        found[link] = {"company":firm,"title":title[:200],"url":link,"date":None,
                       "date_label":"Unknown","location":"Not verified","status":"candidate_only",
                       "salary":"Not verified","eligibility":"Check official listing; active status unverified"}
    return list(found.values())

def read(url):
    req = Request(url,headers={"User-Agent":UA+"/0.6","Accept":"text/html,text/plain"})
    with urlopen(req,timeout=10) as response:
        if urlsplit(response.geturl()).hostname != urlsplit(url).hostname:
            raise RuntimeError("redirect_host_changed")
        raw = response.read(3_000_001)
        if len(raw)>3_000_000:
            raise RuntimeError("response_too_large")
        return raw.decode("utf-8",errors="replace")

def collect(firm, today):
    """Bounded preview of permitted official pages, including SAP pagination."""
    page = firm["urls"][0]
    u = urlsplit(page)
    rules = read(u.scheme+"://"+u.netloc+"/robots.txt")
    if not re.search(r"(?im)^\s*user-agent\s*:",rules):
        raise RuntimeError("robots_unavailable")
    parser = RobotFileParser()
    parser.parse(rules.splitlines())
    if not parser.can_fetch(UA,page):
        raise RuntimeError("robots_disallowed")
    pages = [page]
    if firm["adapter"] == "sap_table":
        if firm["id"] == "deloitte":
            pages.append("https://southasiacareers.deloitte.com/go/Deloitte-India-CA-Jobs/735144/")
        query = parse_qs(u.query,keep_blank_values=True)
        for start in (25,50):
            pages.append(urlunsplit((u.scheme,u.netloc,u.path,urlencode({**query,"startrow":[str(start)]},doseq=True),"")))
    found = {}
    checked = 0
    for target in pages:
        if not parser.can_fetch(UA,target):
            continue
        body = read(target)
        checked += 1
        if firm["adapter"] == "nexdigm_index":
            rows = extract_nexdigm(body,target,firm["name"],today)
        else:
            rows = extract(body,target,firm["name"],today)
        for row in rows:
            found[row["url"]] = row
        time.sleep(max(1.2, parser.crawl_delay(UA) or 0))
    return {"status":"candidate_preview" if found else "no_matches_or_layout_unverified",
            "count":len(found),"pages_checked":checked,"records":list(found.values())}

def main():
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5,minutes=30))).date()
    report = {}
    for firm in json.loads(REGISTRY.read_text(encoding="utf-8")):
        if firm["adapter"] not in {"sap_table","nexdigm_index"}:
            report[firm["id"]] = {"status":"adapter_pending"}
            continue
        try:
            report[firm["id"]] = collect(firm,today)
        except Exception as exc:
            report[firm["id"]] = {"status":"access_or_collection_failed","error":type(exc).__name__}
        print(firm["name"]+": "+report[firm["id"]]["status"]+
              " ("+str(report[firm["id"]].get("count",0))+" candidates)")
    Path("professional-firms-preview.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")

if __name__ == "__main__":
    main()
