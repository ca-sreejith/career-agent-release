"""Preview official recruitment indexes; no Telegram delivery or PDF copying."""
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.robotparser import RobotFileParser
from pathlib import Path
import json
import re

UA = "CareerAgent"
IST = timezone(timedelta(hours=5, minutes=30))
SOURCES = {
    "IBPS": "https://www.ibps.in/recruitment/",
    "Kerala PSC": "https://keralapsc.gov.in/notifications",
}
RELEVANT = re.compile(r"\b(?:account\w*|finance|financial|bank\w*|credit|audit\w*|tax\w*|management trainee|probationary officer|commerce|insurance|assistant|clerk|officer)\b", re.I)
EXCLUDED = re.compile(r"\b(?:result|admit card|call letter|interview|shortlist|promotion|engineer|cyber security|fire|security officer)\b", re.I)

class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None
        self.links = []
    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row, self.links = [], []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        elif tag == "a" and self.cell is not None:
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)
    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
    def handle_endtag(self, tag):
        if tag in ("td","th") and self.cell is not None and self.row is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row:
                self.rows.append((self.row, self.links))
            self.row, self.cell = None, None

def parse_date(s):
    s = s.strip()
    for fmt in ("%d-%b-%Y","%d-%B-%Y","%d-%m-%Y","%d/%m/%Y","%d %b %Y"):
        try:
            return datetime.strptime(s,fmt).date()
        except ValueError:
            continue
    return None

def extract(name, page, body, today):
    parser = Tables()
    parser.feed(body)
    out = []
    for cells, links in parser.rows:
        if len(cells) < 3:
            continue
        title = cells[0]
        # Require the documented three-column layout; no inferred dates.
        if name == "IBPS":
            start, end = parse_date(cells[1]), parse_date(cells[2])
            if not start or not end or not start <= today <= end or end < start:
                continue
            if not RELEVANT.search(title) or EXCLUDED.search(title):
                continue
            # Title matching is not eligibility verification.
            item = dict(title=title, opens=start.isoformat(), closes=end.isoformat(),
                        kind="potential role; check notification", source=name)
        else:
            end = parse_date(cells[2])
            if not end or end < today or not re.search(r"gazette",title,re.I):
                continue
            item = dict(title=title, category_range=cells[1], closes=end.isoformat(),
                        kind="gazette batch; individual role eligibility not verified",source=name)
        item["source_index"] = page
        out.append(item)
    return out

def read(url):
    req = Request(url, headers={"User-Agent": UA+"/0.5", "Accept":"text/html,text/plain"})
    with urlopen(req, timeout=15) as response:
        if urlsplit(response.geturl()).hostname != urlsplit(url).hostname:
            raise RuntimeError("Unexpected redirect host")
        data = response.read(2_000_001)
        if len(data)>2_000_000:
            raise RuntimeError("Response too large")
        return data.decode("utf-8",errors="replace")

def check(name,url,today):
    p = urlsplit(url)
    robots_url = p.scheme+"://"+p.netloc+"/robots.txt"
    # Fail closed for unavailable or ambiguous access policy.
    try:
        rules = read(robots_url)
    except HTTPError as exc:
        raise RuntimeError(f"robots_http_{exc.code}") from None
    except (OSError, URLError):
        raise RuntimeError("robots_network_failure") from None
    if not re.search(r"(?im)^\s*user-agent\s*:",rules):
        raise RuntimeError("Robots policy unavailable or invalid")
    parser = RobotFileParser()
    parser.parse(rules.splitlines())
    if not parser.can_fetch(UA,url):
        raise RuntimeError("Robots policy disallows collection")
    try:
        page = read(url)
    except HTTPError as exc:
        raise RuntimeError(f"index_http_{exc.code}") from None
    except (OSError, URLError):
        raise RuntimeError("index_network_failure") from None
    return extract(name,url,page,today)

def main():
    today = datetime.now(IST).date()
    report = {}
    for name,url in SOURCES.items():
        try:
            rows = check(name,url,today)
            report[name] = {"status":"preview","count":len(rows),"records":rows}
            print(f"{name}: {len(rows)} potential current notices or batches.")
        except Exception as exc:
            reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            report[name] = {"status":"blocked_or_failed","error":reason}
            print(f"{name}: {reason}; no notices used.")
    Path("official-preview.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    if all(v["status"]!="preview" for v in report.values()):
        raise SystemExit(1)

if __name__ == "__main__":
    main()
