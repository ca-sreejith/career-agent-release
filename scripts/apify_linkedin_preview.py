"""Offline quality evaluation for permitted Apify LinkedIn job exports.

This module has no collector, token handling, network calls, publishing or
state writes. A locally valid record is still an unverified discovery lead.
Live collection and reuse require separate approval and source verification.
"""
import argparse
from collections import Counter
import datetime as dt
import json
import re
from pathlib import Path

from scripts import board_discovery, linkedin_identification
from scripts.delivery_rules import IST, commerce_match, experience_text, fresh
from scripts.employer_qualifications import classify
from scripts.lever_jobs import INDIA
from scripts.preview_jobs import clean, timestamp
from scripts.youth4work import FEE

SOURCE = "LinkedIn (unverified lead)"
DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _text(value):
    return clean(value) if isinstance(value, str) else ""


def _time(value):
    if isinstance(value, str) and re.fullmatch(r"\d{10}|\d{13}", value):
        value = int(value)
    return timestamp(value) if isinstance(value, (int, float, str)) and not isinstance(value, bool) else None


def posting_date(row, now):
    """Use the original posting fields, never update or collection time."""
    raw = row.get("postedAt")
    precise = row.get("postedAtTimestamp")
    dates = [_time(v) for v in (raw, precise) if v not in (None, "")]
    if not dates or any(v is None for v in dates):
        return None
    if len(dates) == 2:
        if DATE_ONLY.fullmatch(str(raw)):
            if dates[0].date() not in {dates[1].date(), dates[1].astimezone(IST).date()}:
                return None
        elif abs(dates[0] - dates[1]) > dt.timedelta(minutes=1):
            return None
    value = precise if precise not in (None, "") else raw
    posted = dates[-1]
    # Preserve day-only evidence as day-only, not made-up midnight precision.
    stamp = value if DATE_ONLY.fullmatch(str(value)) else posted.isoformat()
    if not fresh({"posted_at": stamp, "date_label": "Posted"}, now):
        return None
    return stamp, posted.astimezone(IST).date().isoformat() if not DATE_ONLY.fullmatch(str(stamp)) else stamp


def normalise(row, now):
    """Return (sanitised preview record, decision); never assert job is open."""
    if not isinstance(row, dict):
        return None, "malformed"
    link = _text(row.get("link"))
    ident = linkedin_identification.job_id(link)
    given = row.get("id")
    if not ident or str(given or "") != ident:
        return None, "invalid_identity"
    title = _text(row.get("title"))
    company = _text(row.get("companyName"))
    geo = _text(row.get("location"))
    if not title or not company or company.casefold() in {"unknown", "n/a", "confidential"}:
        return None, "missing_employer_or_title"
    if not geo or not INDIA.search(geo):
        return None, "non_india_or_unknown_location"
    date = posting_date(row, now)
    if not date:
        return None, "stale_or_unknown_date"
    expires = row.get("expireAt")
    expiry = _time(expires) if expires not in (None, "") else None
    if expires not in (None, "") and (not expiry or expiry <= now):
        return None, "expired_or_invalid_expiry"
    if row.get("active") is False or row.get("status") and _text(row["status"]).casefold() not in {"active", "open", "published"}:
        return None, "closed_or_unknown_status"
    raw = row.get("descriptionHtml") or row.get("descriptionText")
    if not isinstance(raw, str) or not raw.strip():
        return None, "missing_description"
    if FEE.search(raw):
        return None, "suspected_fee"
    eligibility = classify(title, raw)
    qualifications = eligibility["qualifications"]
    if not qualifications or not commerce_match(title, raw):
        return None, "irrelevant_or_ambiguous_eligibility"
    # A generic graduate requirement alone does not establish commerce fit.
    from scripts.delivery_rules import COMMERCE_ROLE, ROLE
    if set(qualifications) == {"Any graduate"} and not (ROLE.search(title) or COMMERCE_ROLE.search(title)):
        return None, "irrelevant_or_ambiguous_eligibility"
    stamp, day = date
    record = dict(key="linkedin:" + ident, source_job_id=ident, title=title[:200],
                  company=company[:150], geo=geo[:150], date=day, posted_at=stamp,
                  date_label="Posted", expires_at=expiry.isoformat() if expiry else None,
                  link="https://www.linkedin.com/jobs/view/" + ident + "/",
                  qualifications=qualifications, ca_required=eligibility["ca_required"],
                  level=experience_text(raw), kind=_text(row.get("employmentType"))[:100],
                  source=SOURCE, remote=False)
    # Keep an application URL only as an unverified matching hint. Never
    # follow it or expose job poster details, description, or account data.
    direct = board_discovery.safe_url(row.get("applyUrl"))
    if direct and len(direct) <= 1000:
        record["unverified_direct"] = direct
    return record, "candidate"


def evaluate(rows, now):
    if not isinstance(rows, list):
        raise ValueError("Expected a JSON array of vacancy records.")
    found = {}
    counts = Counter(received=len(rows))
    for row in rows:
        record, reason = normalise(row, now)
        if record and record["key"] in found:
            reason = "duplicate"
        elif record:
            found[record["key"]] = record
        counts[reason] += 1
    return list(found.values()), dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="Local JSON export obtained with appropriate permission.")
    args = parser.parse_args()
    try:
        _, counts = evaluate(json.loads(args.export.read_text(encoding="utf-8")), dt.datetime.now(dt.timezone.utc))
    except (OSError, ValueError, TypeError):
        print("The permitted export could not be evaluated.")
        return 1
    print(json.dumps({"status": "offline_preview_only", "counts": counts}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
