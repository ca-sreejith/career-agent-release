"""Manual preview of commerce roles. No public publishing or paid services."""
import datetime as dt
import json
import re
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

ENDPOINT = "https://himalayas.app/jobs/api/search"
QUERIES = ("accountant", "finance", "audit", "tax", "payroll", "business analyst",
           "marketing", "human resources", "procurement", "banking", "compliance")
ROLE = re.compile(r"\b(account(?:ant|ing|s payable|s receivable|s executive)|bookkeep\w*|finance|financial|fp&a|audit\w*|tax\w*|payroll|business analyst|marketing|human resources|hr|recruit\w*|procurement|banking|credit analyst|compliance|treasury|controller|investment|valuation|sales|commerce|product control|fund account(?:ant|ing)|controllership|equity research|sector analyst|ratings? analyst|credit research|credit risk|financial modelling|due diligence|fdd|transaction advisory|deal advisory|m\s*&\s*a|forensic accounting|risk advisory|gst|articleship|chartered accountants?|semi[-\s]+qualified ca|ca finalist|ca fresher|ca inter)\b", re.I)
QUAL = {
    "B.Com": r"\bb[.\s-]*com\b|bachelor of commerce",
    "M.Com": r"\bm[.\s-]*com\b|master of commerce",
    "BBA": r"\bbba\b", "MBA": r"\bmba\b",
    "CA": r"\bchartered accountants?\b|\b(?:semi[-\s]+qualified|part[-\s]+qualified|newly[-\s]+qualified|qualified|fresher)\s+CAs?\b|\bCA\s*[- ]?\s*(?:qualified|intermediate|finalist|inter|final|fresher|semi[-\s]+qualified|part[-\s]+qualified|pass(?:ed)?)\b",
    "CMA": r"\bcma\b|cost and management accountant",
    "ACCA": r"\bacca\b", "CS": r"\bcompany secretary\b"
}

def clean(value):
    return " ".join(str(value or "").split())

def timestamp(value):
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(value / (1000 if value > 1e11 else 1), dt.timezone.utc)
        t = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return t.replace(tzinfo=dt.timezone.utc) if t.tzinfo is None else t
    except (ValueError, TypeError, OverflowError, OSError):
        return None

def normalise(row, now):
    title, company = clean(row.get("title")), clean(row.get("companyName"))
    if not title or not company or not ROLE.search(title):
        return None
    if "locationRestrictions" not in row:
        return None
    countries = row["locationRestrictions"]
    if not isinstance(countries, list):
        return None
    codes = [clean(x.get("alpha2") or x.get("name") if isinstance(x, dict) else x).lower() for x in countries]
    if countries and not any(x in ("in", "india") for x in codes):
        return None
    zones = row.get("timezoneRestrictions")
    if zones is None or not isinstance(zones, list):
        return None
    if zones and not any(clean(x) in ("+05:30", "UTC+05:30", "GMT+05:30", "5.5") for x in zones):
        return None
    expiry, published = timestamp(row.get("expiryDate")), timestamp(row.get("pubDate"))
    if not expiry or expiry <= now or not published or published > now + dt.timedelta(hours=1) or published < now - dt.timedelta(days=14):
        return None
    link = clean(row.get("applicationLink"))
    url = urlsplit(link)
    if url.scheme != "https" or url.hostname not in ("himalayas.app", "www.himalayas.app") or url.username or url.password:
        return None
    body = re.sub(r"<[^>]+>", " ", str(row.get("description") or ""))
    if re.search(r"\b(?:pay|payment|fee)\s+(?:an?\s+)?(?:application|registration|recruitment)\s+fee\b|\brefundable security deposit\b", body, re.I):
        return None
    quals = [name for name, pattern in QUAL.items() if re.search(pattern, body, re.I)]
    seniority = row.get("seniority") or []
    if isinstance(seniority, list):
        seniority = ", ".join(map(str, seniority))
    return {
        "id": clean(row.get("guid")) or link, "title": title, "company": company,
        "location": "Remote — India" if countries else "Remote — worldwide",
        "qualification_mentions": quals, "seniority": clean(seniority) or "Not stated",
        "type": clean(row.get("employmentType")) or "Not stated",
        "posted": published.date().isoformat(), "expires": expiry.date().isoformat(),
        "link": link, "source": "Himalayas", "source_home": "https://himalayas.app"
    }

def collect():
    now = dt.datetime.now(dt.timezone.utc)
    found, fingerprints, errors = {}, set(), []
    for q in QUERIES:
        try:
            req = Request(ENDPOINT + "?" + urlencode({"q": q, "country": "IN", "sort": "recent"}),
                          headers={"Accept": "application/json", "User-Agent": "CareerAgent/0.1"})
            with urlopen(req, timeout=20) as response:
                payload = json.load(response)
            if not isinstance(payload.get("jobs"), list):
                raise ValueError("unexpected response schema")
            for row in payload["jobs"]:
                item = normalise(row, now)
                if item:
                    fingerprint = (item["title"].casefold(), item["company"].casefold(), item["location"])
                    if item["id"] not in found and fingerprint not in fingerprints:
                        found[item["id"]] = item
                        fingerprints.add(fingerprint)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            errors.append(q + ": " + type(exc).__name__)
            if getattr(exc, "code", None) == 429:
                break
        time.sleep(1)
    return sorted(found.values(), key=lambda j: j["posted"], reverse=True), errors

def main():
    jobs, errors = collect()
    with open("preview.json", "w", encoding="utf-8") as output:
        json.dump({"count": len(jobs), "errors": errors, "jobs": jobs}, output, indent=2, ensure_ascii=False)
    print(f"Matched {len(jobs)} unique remote commerce vacancies; {len(errors)} failed queries.")
    if errors:
        print("Source errors:", "; ".join(errors))
        raise SystemExit(1)

if __name__ == "__main__":
    main()
