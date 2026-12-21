"""Shared freshness, CA requirement evidence and persistent delivery queue."""
import datetime as dt
import re
import html
import hashlib
from urllib.parse import urlsplit, parse_qsl, urlencode
from scripts.preview_jobs import timestamp, ROLE, QUAL

IST = dt.timezone(dt.timedelta(hours=5,minutes=30))
CA_TOKEN = r"(?:chartered accountants?|\bCA\b|CA\s*(?:inter(?:mediate)?|finalist|final|fresher)|(?:semi[- ]qualified|part[- ]qualified)\s+CA)"
OPTIONAL = re.compile(r"\b(?:preferred|preferable|desirable|advantage|nice to have|bonus|optional|not required|not mandatory|or equivalent|a plus|an asset|would be a plus)\b",re.I)
ALTERNATIVE = re.compile(r"\b(?:MBA|CMA|ACCA|CPA|CS|B\.?\s*Com|M\.?\s*Com|BBA|degree)\b",re.I)
REQUIRED = re.compile(r"\b(?:required|mandatory|must(?:\s+have|\s+be)?|minimum qualification|essential qualification|eligibility|qualifications?|educational requirements?|education|qualified chartered accountant|qualified CA)\b",re.I)
CA_TITLE = re.compile(r"^(?:(?:(?:newly[- ]qualified|qualified|semi[- ]qualified|part[- ]qualified)\s+CA\b)|(?:(?:junior|senior|qualified)\s+)?chartered accountants?\b|CA\s+(?:finalist|intermediate|inter|fresher|qualified)\b)",re.I)

TECH_TITLE = re.compile(r"\b(?:software engineer|software developer|programmer|devops|solution architect|data engineer|web developer|mechanical engineer|civil engineer|electrical engineer|registered nurse|medical doctor)\b",re.I)
COMMERCE_ROLE = re.compile(r"\b(?:company secretary|accounts? (?:assistant|executive|officer|manager|clerk|associate|trainee|intern)|industrial training|article assistant|article trainee|commercial|costing|cost accountant|operations executive|business development|customer relationship|management trainee|insurance|underwriting|claims analyst|reconciliation|financial operations|order to cash|record to report|procure to pay|procurement|supply chain|human resource|talent acquisition|recruiter|GST|secretarial)\b",re.I)

def commerce_match(title, body="", extra=False):
    if not title or TECH_TITLE.search(title):
        return False
    return bool(extra or ROLE.search(title) or COMMERCE_ROLE.search(title) or any(re.search(pattern, str(title)+" "+str(body or ""),re.I) for pattern in QUAL.values()))

def required_ca(title, body):
    """Conservative evidence: exclude optional and alternative-only wording."""
    if CA_TITLE.search(title or "") and not OPTIONAL.search(title) and not ALTERNATIVE.search(title):
        return True
    raw = html.unescape(str(body or ""))
    raw = re.sub(r"</(?:p|li|div|h[1-6])>|<br\s*/?>","\n",raw,flags=re.I)
    raw = re.sub(r"<[^>]+>"," ",raw)
    # Read complete qualification lines; do not infer CA from incidental mentions.
    for line in re.split(r"[\n;]+",raw):
        if re.search(CA_TOKEN,line,re.I) and REQUIRED.search(line) and not OPTIONAL.search(line) and not ALTERNATIVE.search(line):
            return True
    return False

def fresh(job, now):
    if job.get("date_label","Listed") not in {"Listed","Posted","Date posted"}:
        return False
    value = job.get("posted_at") or job.get("date")
    if not value:
        return False
    parsed = timestamp(value)
    if parsed is None:
        return False
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}",str(value)):
        today = now.astimezone(IST).date()
        if not today-dt.timedelta(days=7) <= parsed.date() <= today:
            return False
    elif not now-dt.timedelta(days=7) <= parsed <= now:
        return False
    expiry = timestamp(job.get("expires_at"))
    return (not job.get("expires_at") or (expiry is not None and expiry > now))

def url_fingerprint(job):
    try:
        u=urlsplit(job.get("link",""))
        if u.scheme!="https" or not u.hostname or u.username or u.password:
            return None
        query=urlencode(sorted((k,v) for k,v in parse_qsl(u.query,keep_blank_values=True) if not k.casefold().startswith("utm_") and k.casefold() not in {"source","ref","trackingid"}))
        return hashlib.sha256((u.hostname+u.path.rstrip("/")+"?"+query).encode()).hexdigest()
    except (ValueError,TypeError):
        return None

def delivery_done(job, delivered):
    if job["key"] in delivered or job.get("legacy_key") in delivered:
        return True
    fp=url_fingerprint(job)
    return bool(fp and any(v.get("url_fingerprint")==fp for v in delivered.values()))

def reservation(job,now):
    return {"at":now.isoformat(),"status":"pending","url_fingerprint":url_fingerprint(job)}

def experience_text(body):
    body=html.unescape(re.sub(r"<[^>]+>"," ",str(body or "")))
    match=re.search(r"\b(?:minimum\s+|at least\s+)?\d{1,2}(?:\s*[-–]\s*\d{1,2}|\s*\+)?\s+years?\s+(?:of\s+)?(?:relevant\s+|professional\s+|work\s+|post[- ]qualification\s+)?experience\b",body,re.I)
    return match.group(0) if match else "See employer listing"

def refresh_queue(state, jobs, now):
    """Keep unserved vacancies across runs, expire them, never queue raw descriptions."""
    queue = state.setdefault("vacancy_queue",{})
    for key, job in list(queue.items()):
        if not fresh(job,now):
            if not delivery_done(job,state.get("jobs",{})):
                metrics=state.setdefault("delivery_metrics",{})
                metrics["expired_unpublished"]=metrics.get("expired_unpublished",0)+1
            del queue[key]
    for job in jobs:
        if fresh(job,now):
            queue[job["key"]] = job
    for key, job in list(queue.items()):
        public_done = delivery_done(job,state.get("jobs",{}))
        private_done = not job.get("ca_required",False) or delivery_done(job,state.get("private_ca_jobs",{}))
        if public_done and private_done:
            del queue[key]
    return list(queue.values())

def public_batches(jobs, formatter, limit=5, max_units=3600, footer="", max_jobs=None):
    """Pack oldest eligible vacancies, counting the optional one-per-message footer."""
    batches, current, parts = [], [], []
    separator = "\n\n"
    def render(items):
        return separator.join(items) + ("\n\n" + footer if footer else "")
    def units(text):
        return len(text.encode("utf-16-le")) // 2
    for job in jobs:
        part = formatter(job)
        if units(render([part])) > max_units:
            continue
        if parts and (units(render(parts + [part])) > max_units or (max_jobs is not None and len(current)>=max_jobs)):
            batches.append((render(parts), current))
            if len(batches) >= limit:
                return batches
            current, parts = [], []
        current.append(job)
        parts.append(part)
    if parts and len(batches) < limit:
        batches.append((render(parts), current))
    return batches
