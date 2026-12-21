"""Jobicy integration: private preview or controlled public publishing."""
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from scripts.preview_jobs import ROLE, QUAL, clean, timestamp
from scripts import youth4work, lever_jobs, preview_jobs, greenhouse_jobs, official_careers, board_discovery, smartrecruiters_jobs, external_careers, public_big4
from scripts.salary import jobicy_salary
from scripts.source_verification import approved_boards, approved_smartrecruiters, verified_current_jobs
from scripts.delivery_rules import IST, required_ca, commerce_match, fresh as is_fresh, refresh_queue, public_batches, delivery_done, reservation
from scripts import state_store, quality_control, system_health, browser_collection, barclays_jobs, capgemini_jobs, crowe_jobs, employer_expansion
from scripts.priority_jobs import ca_match, employer_tags, load_registry, select_private, private_match_reason

API = "https://jobicy.com/api/v2/remote-jobs?count=100"
UTC = dt.timezone.utc
MAX_POSTS = 15

def normalise(row, now):
    title, company = clean(row.get("jobTitle")), clean(row.get("companyName"))
    geo = clean(row.get("jobGeo"))
    if not title or not company:
        return None
    # Conservative exact matching: no inference from regional labels.
    if geo.casefold() not in {"india", "anywhere", "worldwide", "global"}:
        return None
    published = timestamp(row.get("pubDate"))
    if not published or not now - dt.timedelta(days=7) <= published <= now:
        return None
    expiry = timestamp(row.get("expiryDate") or row.get("expiresAt"))
    if expiry and expiry <= now:
        return None
    if row.get("status") and str(row["status"]).casefold() not in {"active", "published", "open"}:
        return None
    link = clean(row.get("url"))
    url = urlsplit(link)
    if url.scheme != "https" or url.hostname not in {"jobicy.com", "www.jobicy.com"} or not url.path.startswith("/jobs/") or url.username or url.password:
        return None
    body = html.unescape(re.sub(r"<[^>]+>", " ", str(row.get("jobDescription") or "")))
    if not commerce_match(title,body):
        return None
    if re.search(r"\b(?:application|registration|recruitment|training|processing)\s+fee\b|\bsecurity deposit\b", body, re.I):
        return None
    if geo.casefold() != "india" and re.search(r"\b(?:us|u\.s\.|united states|uk|united kingdom|canada|europe)\s+only\b|\bonly\s+(?:in|within)\s+(?:the\s+)?(?:us|uk|united states|united kingdom|canada|europe)\b", body, re.I):
        return None
    # Title/company fingerprint also catches relisted IDs. Retain for 30 days.
    fingerprint = hashlib.sha256((title.casefold()+"|"+company.casefold()+"|"+geo.casefold()).encode()).hexdigest()
    quals = [name for name, pattern in QUAL.items() if re.search(pattern, title+" "+body, re.I)]
    typ = row.get("jobType")
    if isinstance(typ, list):
        typ = ", ".join(map(str, typ))
    return dict(key=fingerprint, title=title[:200], company=company[:150], geo=geo,
                date=published.date().isoformat(), posted_at=published.isoformat(), date_label="Posted", link=link, qualifications=quals,
                ca_required=required_ca(title,row.get("jobDescription")), expires_at=expiry.isoformat() if expiry else None,
                level=clean(row.get("jobLevel"))[:100] or "Not stated",
                kind=clean(typ)[:100] or "Not stated", source="Jobicy", salary_display=jobicy_salary(row), remote=True)

def collect(now):
    req = Request(API, headers={"Accept":"application/json","User-Agent":"CareerAgent/0.2"})
    with urlopen(req, timeout=30) as resp:
        payload = json.load(resp)
    if not isinstance(payload.get("jobs"), list):
        raise RuntimeError("Unexpected Jobicy response schema")
    found = {}
    for row in payload["jobs"]:
        job = normalise(row, now)
        if job:
            found.setdefault(job["key"], job)
    return sorted(found.values(), key=lambda j:j["date"], reverse=True)

def job_tags(j):
    tags = ["#CommerceJobs", "#RemoteJobs" if j.get("remote") is True else "#IndiaJobs"]
    geo = j.get("geo","")
    role = " ".join([j["title"], j.get("department","")])
    if re.search(r"\b(?:kerala|kochi|cochin|kollam|trivandrum|thiruvananthapuram|kozhikode|calicut|thrissur|kottayam|palakkad|kannur|alappuzha|malappuram)\b",geo,re.I):
        tags.append("#KeralaJobs")
    for pattern, tag in [
        (r"\b(?:intern|internship)\b","#Internship"),
        (r"\barticleship\b","#Articleship"),
        (r"\bindustrial training\b","#IndustrialTraining"),
        (r"\b(?:trainee|fresher|fresh graduate|entry.level)\b","#EntryLevel"),
        (r"\b(?:finance|financial|treasury|fp&a)\b","#FinanceJobs"),
        (r"\b(?:accounting|accountant|accounts|bookkeeping)\b","#AccountingJobs"),
        (r"\baudit\b","#AuditJobs"),
        (r"\b(?:tax|taxation|gst)\b","#TaxJobs"),
        (r"\b(?:banking|credit|lending)\b","#BankingJobs"),
        (r"\b(?:marketing|sales)\b","#MarketingJobs"),
        (r"\b(?:human resources|hr|recruitment)\b","#HRJobs"),
    ]:
        if re.search(pattern, role+" "+j.get("kind","")+" "+j.get("level",""), re.I):
            tags.append(tag)
    tags.extend(employer_tags(j, load_registry()))
    if ca_match(j):
        tags.append("#CAJobs")
    return " ".join(dict.fromkeys(tags))

def _line(value):
    return " ".join(str(value or "").split())


def _known(value):
    value = _line(value)
    return value if value.casefold() not in {"", "not stated", "not disclosed", "unknown", "see listing", "see employer listing", "see original listing", "n/a", "unspecified"} else ""


def posting_display(j):
    if j.get("date_evidence")=="workday_bounded_relative_date":
        observed=timestamp(j.get("date_observed_at"))
        if observed and type(j.get("date_window_days")) is int:
            return "Within "+str(j["date_window_days"])+" days as of "+observed.astimezone(IST).strftime("%d %b %Y")+" (employer-reported)"
    return j.get("date","")


def display_location(j):
    geo = _line(j.get("geo"))
    geo = re.sub(r"(?i)(?:,\s*|^)IN$", lambda m: ", India" if m[0].startswith(",") else "India", geo)
    return ("Remote — " if j.get("remote") is True else "") + geo


def display_title(j):
    # Only remove an exact standalone city already shown on the location line.
    # Never remove job level, specialization, department or a multi-city title.
    title = _line(j.get("title"))
    city = _line(j.get("geo")).split(",", 1)[0].strip()
    parts = [p.strip() for p in title.split("|")]
    if city and len(parts)>2:
        kept = [p for p in parts if p.casefold()!=city.casefold()]
        if len(kept)>=2 and len(kept)==len(parts)-1:
            return " | ".join(kept)
    return title


def readable_posting_date(j):
    value = posting_display(j)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}",str(value)):
        try:
            return dt.date.fromisoformat(value).strftime("%d %b %Y").lstrip("0")
        except ValueError:
            pass
    return _line(value)


def display_source(j):
    """Human-readable provenance; never promote a job-board lead to official."""
    source = _known(j.get("source"))
    company = _known(j.get("company"))
    if source in {"Official employer careers", browser_collection.SOURCE,
                  barclays_jobs.SOURCE, capgemini_jobs.SOURCE, crowe_jobs.SOURCE,
                  employer_expansion.SOURCE}:
        portals = {
            "deloitte": "Deloitte Careers",
            "deloitte_usi": "Deloitte USI Careers",
            "ey": "EY Careers",
            "pwc_india_public": "PwC India Careers",
            "pwc_ac": "PwC AC Careers",
            "pwc_sdc": "PwC SDC Careers",
            "kpmg_india": "KPMG India Careers",
            "kpmg_kgs_public": "KPMG KGS Careers",
            "kpmg_kdn_public": "KPMG KDN Careers",
            "crowe_india": "Crowe Careers",
        }
        return portals.get(j.get("source_board")) or (company + " Careers" if company else source)
    if source in {"Employer via Lever", "Employer via Greenhouse", "Employer via SmartRecruiters"}:
        platform = source.removeprefix("Employer via ")
        return company + " Careers (" + platform + ")" if company else source
    return source or "Not stated"


def format_job(j):
    # Keep the exact original URL in internal batching data. The Telegram
    # transport renders it as a short text_link with the same destination.
    lines = ["💼 " + display_title(j), _line(j["company"]) + " · " + display_location(j)]
    qualifications = ", ".join(_line(q) for q in j.get("qualifications", []) if _known(q))
    labels={"required":"Required","required_all":"Required (all)","alternative":"Alternatives mentioned","preferred":"Preferred","mentioned":"Qualification mentioned"}
    requirements=j.get("eligibility_requirements",[])
    if requirements:
        for item in requirements:
            credentials=", ".join(item["credentials"])
            lines.append(labels.get(item["condition"],"Qualification mentioned")+": "+credentials)
    elif qualifications:
        lines.append("Qualifications mentioned: "+qualifications+" (confirm requirements)")
    experience=_known(j.get("level"))
    lines.append("Experience: "+(experience or "Not confirmed — see listing"))
    category=experience_category(j)
    if category!="Unconfirmed": lines.append(category)
    if kind := _known(j.get("kind")):
        lines.append(kind)
    salary = _known(j.get("salary_display"))
    if not salary and j.get("salary"):
        salary = "₹" + _line(j["salary"]) + " lakh/year"
    if salary:
        lines.append("Salary: " + salary)
    if j.get("date"):
        lines.append("Posted: " + readable_posting_date(j))
    if j.get("_applications"):
        lines.append("Source: "+display_source(j)+" · "+str(len(j["_applications"]))+" requisitions")
        for n,application in enumerate(j["_applications"],1):
            lines.append("Apply "+str(n)+": "+_line(application["link"]))
    else:
        lines.append("Source: " + display_source(j) + " · Apply / full eligibility: " + _line(j["link"]))
    if j.get("discovered_on"):
        boards = {"linkedin":"LinkedIn","indeed":"Indeed","naukri":"Naukri"}
        labels = [boards[x] for x in j["discovered_on"] if x in boards]
        if labels:
            lines.append("Also on: " + ", ".join(labels))
    return "\n".join(lines)


def experience_category(job):
    """Do not classify a missing experience field as fresher eligibility."""
    value=_known(job.get("level"))
    if re.search(r"\b(?:fresher|entry.level|no experience required)\b",value,re.I):
        return "#EntryLevel"
    m=re.match(r"(?:minimum\s+|at least\s+)?(\d+)\s*(?:[-–]\s*\d+|\+)?\s*years?\b",value,re.I)
    if m:
        return "#EntryLevel" if int(m[1])==0 else "#Experienced"
    return "Unconfirmed"


def grouped_public_batches(jobs, footer, limit=MAX_POSTS):
    """Group only exact material evidence, never suppress different requisitions.
    Pack at most five visible cards, twelve verified IDs per card; all links are retained.
    """
    groups={}
    for j in jobs:
        fingerprint=j.get("eligibility_fingerprint")
        material=(j.get("company"),j.get("source"),j.get("source_board"),j.get("title"),j.get("geo"),
                  j.get("date"),j.get("posted_at"),j.get("level"),j.get("kind"),j.get("salary_display"),j.get("salary"),
                  j.get("expires_at"),j.get("remote"),j.get("ca_required"),fingerprint)
        key=material if fingerprint else ("individual",j["key"])
        groups.setdefault(key,[]).append(j)
    cards=[]
    for rows in groups.values():
        for i in range(0,len(rows),12):
            chunk=rows[i:i+12]
            card=dict(chunk[0])
            if len(chunk)>1:
                card["_applications"]=chunk
            cards.append((card,chunk))
    # Preserve chronological order by first appearance, group employers within individual messages.
    batches=[]
    current=[]
    def render(cards):
        header=cards[0][0]["company"]+" | Career opportunities"
        parts=[]
        for n,(card,_) in enumerate(cards,1):
            part=format_job(card).replace("💼 ",f"💼 {n}. ",1)
            # Company name is already in the header.
            part=part.replace(_line(card["company"])+" · "+display_location(card),display_location(card),1)
            parts.append(part)
        tags=[]
        for card,_ in cards:
            tags.extend(t for t in job_tags(card).split() if t in {"#CAJobs","#TaxJobs","#AuditJobs","#FinanceJobs","#AccountingJobs","#KeralaJobs","#Internship","#Articleship"})
        suffix=" ".join(dict.fromkeys(tags))[:120]
        return header+"\n\n"+"\n\n────────────\n\n".join(parts)+"\n\n"+(suffix+"\n" if suffix else "")+footer
    for card in cards:
        candidate=current+[card]
        fits=(len(candidate)<=5 and (not current or current[0][0]["company"]==card[0]["company"])
              and len(render(candidate).encode("utf-16-le"))//2<=3600)
        if not fits and current:
            batches.append((render(current),[j for _,rows in current for j in rows]))
            current=[]
            if len(batches)>=limit: return batches
        if len(render([card]).encode("utf-16-le"))//2>3600:
            # Long application URLs should never strand a group. Fall back to single cards.
            for row in card[1]:
                if len(batches)>=limit: return batches
                single=[(row,[row])]
                if len(render(single).encode("utf-16-le"))//2<=3600:
                    batches.append((render(single),[row]))
            continue
        current.append(card)
    if current and len(batches)<limit:
        batches.append((render(current),[j for _,rows in current for j in rows]))
    return batches


def public_footer():
    url = os.environ.get("CAREER_CHANNEL_URL", "").strip().rstrip("/")
    if not re.fullmatch(r"https://t\.me/[A-Za-z][A-Za-z0-9_]{4,31}", url):
        raise RuntimeError("Public channel link not configured")
    return "More jobs: " + url


def telegram_entities(message):
    """Explicit link entities preserve plain text and use Telegram UTF-16 offsets."""
    entities = []
    def add(match, kind, url=None):
        start, end = match.span(1)
        entity = {
            "type": kind,
            "offset": len(message[:start].encode("utf-16-le")) // 2,
            "length": len(message[start:end].encode("utf-16-le")) // 2,
        }
        if url is not None:
            entity["url"] = url
        entities.append(entity)

    # Bold each role title without HTML; retain explicit short channel URLs.
    for match in re.finditer(r"(?m)^💼 ([^\r\n]+)$", message):
        add(match, "bold")
    for match in re.finditer(r"(?m)^(?:(?:Source: [^\r\n]+ · )?Apply / full eligibility: |Source website: |More verified commerce vacancies: |More jobs: )(https://[^\s]+)$", message):
        add(match, "url")
    return sorted(entities, key=lambda e: e["offset"])

def telegram_payload(message):
    """Convert only the publisher's exact application line into a native link.

    No HTML interpretation, URL shortener or redirect. Telegram's text_link
    offsets use the rendered text's UTF-16 units, including non-BMP characters.
    Admin alerts, ordinary source URLs and the visible channel URL are unchanged.
    """
    pattern = re.compile(r"(?m)^(?P<source>Source: [^\r\n]+ · )?(?:Apply / full eligibility|Apply (?P<number>\d+)): (?P<url>https://[^\s]+)$")
    pieces, links = [], []
    cursor = 0
    for match in pattern.finditer(message):
        url = match["url"]
        try:
            parsed = urlsplit(url)
            if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None,443):
                continue
        except ValueError:
            continue
        # The public listing keeps its actual source next to the short link.
        # Leave the private digest's existing link label unchanged.
        prefix = match["source"] or ""
        label = "Apply "+match["number"]+" ↗" if match["number"] else "Apply ↗" if prefix else "View vacancy & apply"
        pieces.append(message[cursor:match.start()] + prefix)
        offset = len("".join(pieces).encode("utf-16-le"))//2
        pieces.append(label)
        links.append({"type":"text_link","offset":offset,
                      "length":len(label.encode("utf-16-le"))//2,"url":url})
        cursor = match.end()
    pieces.append(message[cursor:])
    display = "".join(pieces)
    return display, sorted(telegram_entities(display)+links,key=lambda e:e["offset"])


class TelegramRejected(RuntimeError):
    """Telegram explicitly rejected the request; delivery did not occur."""

def telegram(chat, message, silent=False):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or not chat:
        raise RuntimeError("Missing Telegram configuration")
    try:
        display, entities = telegram_payload(message)
        req = Request("https://api.telegram.org/bot"+token+"/sendMessage",
                      data=urlencode({"chat_id":chat,"text":display,
                                      "disable_web_page_preview":"true","disable_notification":str(silent).lower(),
                                      "entities":json.dumps(entities)}).encode(), method="POST")
        with urlopen(req, timeout=20) as resp:
            result = json.load(resp)
        if not result.get("ok"):
            raise TelegramRejected("Telegram rejected message")
        return (result.get("result") or {}).get("message_id")
    except HTTPError as exc:
        if exc.code in (400,401,403,429):
            raise TelegramRejected("Telegram explicitly rejected delivery") from None
        raise RuntimeError("Telegram delivery failed or uncertain; review before retrying") from None
    except TelegramRejected:
        raise
    except Exception:
        raise RuntimeError("Telegram delivery failed or uncertain; review before retrying") from None

def save(state):
    state_store.save(state)


def collect_himalayas(now):
    batch, errors = preview_jobs.collect()
    if errors:
        raise RuntimeError("Himalayas query failure")
    output = []
    for j in batch:
        title, company, geo = j["title"], j["company"], j["location"]
        key = hashlib.sha256((title.casefold()+"|"+company.casefold()+"|"+geo.casefold()).encode()).hexdigest()
        output.append(dict(key=key, title=title, company=company, geo=geo.replace("Remote — ", ""),
                           date=j["posted"], link=j["link"], qualifications=j["qualification_mentions"],
                           level=j["seniority"], kind=j["type"], source="Himalayas",
                           source_home="https://himalayas.app", remote=True))
    return output

def configured_sources(mode, cfg, state, now):
    def official_batch(n):
        boards = [b for b in cfg.get("official_employers", [])
                  if b.get("enabled", True) and (mode == "preview" or b.get("approved_for_publishing") is True)]
        if mode != "publish":
            return official_careers.collect(n, boards)
        progress = state.setdefault("official_progress", {})
        return official_careers.collect(n, boards, progress, {k:j for k,j in state.get("vacancy_queue",{}).items() if not delivery_done(j,state.get("jobs",{})) or (j.get("ca_required") and not delivery_done(j,state.get("private_ca_jobs",{})))})

    adapter_health=state.setdefault("adapter_health",{}) if mode=="publish" else {}
    adapters = {
        "youth4work": youth4work.collect,
        "jobicy": collect,
        "himalayas": collect_himalayas,
        "lever": lambda n: lever_jobs.collect(n, approved_boards(cfg) if mode == "publish" else cfg["lever_employers"], adapter_health.setdefault("lever",{})),
        "greenhouse": lambda n: greenhouse_jobs.collect(n, cfg.get("greenhouse_employers",[])),
        "employer_expansion": lambda n: employer_expansion.collect(n,cfg,adapter_health.setdefault("employer_expansion",{})),
        "crowe_india": lambda n: crowe_jobs.collect(n,cfg,adapter_health.setdefault("crowe_india",{})),
        "capgemini_india": lambda n: capgemini_jobs.collect(n,cfg,adapter_health.setdefault("capgemini_india",{})),
        "barclays_india": lambda n: barclays_jobs.collect(n,cfg,adapter_health.setdefault("barclays_india",{})),
        "browser_big4": lambda n: browser_collection.collect(n,cfg,adapter_health.setdefault("browser_big4",{})),
        "public_big4": lambda n: public_big4.collect(n,cfg.get("public_big4_employers",[])) if mode=="preview" else [],
        "external_careers": lambda n: external_careers.collect(n,cfg.get("external_employers",[])) if mode=="preview" else [],
        "smartrecruiters": lambda n: smartrecruiters_jobs.collect(n, approved_smartrecruiters(cfg) if mode=="publish" else cfg.get("smartrecruiters_employers",[]), adapter_health.setdefault("smartrecruiters",{})),
        "official_careers": official_batch,
    }
    legacy = {"youth4work": "last_india_poll", "jobicy": "last_poll"}
    polls = state.setdefault("preview_source_polls" if mode == "preview" else "source_polls", {})
    selected = []
    for item in cfg["sources"]:
        name = item["id"]
        if not item["enabled"] or (mode == "publish" and not item["publish"]):
            continue
        if name not in adapters:
            raise RuntimeError("Enabled source has no approved adapter: " + name)
        interval = max(1, int(item["interval_hours"]))
        last = timestamp(polls.get(name) or (state.get(legacy.get(name, "")) if mode == "publish" else None))
        # The cron and source intervals share a two-hour cadence. A small
        # scheduling tolerance avoids skipping a full cycle on second-level jitter.
        grace = dt.timedelta(minutes=2) if mode == "publish" and interval == 2 else dt.timedelta()
        if name=="employer_expansion":
            if employer_expansion.due(cfg,state,now,mode):
                selected.append((name,adapters[name]))
            continue
        if not last or now-last >= dt.timedelta(hours=interval)-grace:
            selected.append((name, adapters[name]))
    return selected

def official_health(state, now, previous):
    reports = {firm: mem.get("health", {}) for firm, mem in state.get("official_progress", {}).items()}
    relevant = {firm: r for firm, r in reports.items() if r.get("last_attempt") == now.isoformat()}
    statuses = {firm: r.get("status", "unknown") for firm,r in relevant.items()}
    status = ("error" if not statuses or all(s in ("error","restricted") for s in statuses.values()) else
              "partial" if any(s != "ok" for s in statuses.values()) else "ok")
    return {"status":status, "last_attempt":now.isoformat(),
            "matches":sum(r.get("matches",0) for r in relevant.values()),
            "consecutive_failures":previous.get("consecutive_failures",0)+1 if status=="error" else 0,
            "employers":statuses}


def official_notices(state, now, previous):
    notices = []
    for firm, memory in state.get("official_progress", {}).items():
        r = memory.get("health", {})
        if r.get("last_attempt") != now.isoformat():
            continue
        status = r.get("status")
        prev = previous.get("employers",{}).get(firm)
        count = r.get("consecutive_failures",0)
        if status in ("error","restricted") and not r.get("cooldown") and (prev != status or count in (1,3) or (count and count%12==0)):
            notices.append(f"Official {firm}: {status}; {r.get('reason') or r.get('error') or (r.get('last_error') or {}).get('http') or 'review logs'}")
        elif prev in ("error","restricted") and status not in ("error","restricted"):
            notices.append(f"Official {firm}: recovered ({status})")
        elif status=="partial" and prev!="partial":
            notices.append(f"Official {firm}: partial coverage — {r.get('pending',0)} candidates pending")
    return notices


def reconcile_official(state):
    """Summarize observed IDs and durable delivery records; not a market total."""
    summary = {}
    for firm, memory in state.get("official_progress", {}).items():
        ids = memory.get("ids", {})
        checked = [v for v in ids.values() if v.get("checked")]
        verified = [v for v in checked if v.get("result") == "verified"]
        keys = {v.get("delivery_key") for v in verified if v.get("delivery_key")}
        public = state.get("jobs", {})
        private = state.get("private_ca_jobs", {})
        summary[firm] = {"observed":len(ids), "checked":len(checked),
                         "unchecked":len(ids)-len(checked), "verified":len(verified),
                         "not_verified_or_ineligible":sum(v.get("result")=="not_verified_or_ineligible" for v in checked),
                         "unique_delivery_keys":len(keys),
                         "legacy_suppressed_ids":sum(v.get("legacy_delivery_key") in public for v in verified),
                         "public_sent":sum(public.get(k,{}).get("status")=="sent" for k in keys),
                         "public_reserved":sum(public.get(k,{}).get("status")=="pending" for k in keys),
                         "private_sent":sum(private.get(k,{}).get("status")=="sent" for k in keys),
                         "queued":sum(k in state.get("vacancy_queue",{}) for k in keys)}
    state["official_reconciliation"] = summary
    return summary


def private_ca_digest(candidates):
    """Build one bounded digest; source URLs remain directly clickable."""
    message = "🔔 PERSONAL CA JOB ALERT\nCA / semi-qualified / CA finalist matches.\nCheck the original listing for eligibility.\n"
    registry = load_registry()
    included = []
    for j in candidates:
        reason = private_match_reason(j, registry)
        if not reason:
            continue
        salary = j.get("salary_display") or ("₹"+j["salary"]+" lakh/year" if j.get("salary") else "Not disclosed in available data")
        item = "\n"+j["title"]+" | "+j["company"]+"\n"+j["geo"]+"\nMatch: "+reason+"\nDate posted: "+posting_display(j)+"\nExperience: "+j["level"]+"\nSalary: "+salary+"\nApply / full eligibility: "+j["link"]+"\n"
        if j.get("discovered_on"):
            item += "Also discovered on: " + ", ".join({"linkedin":"LinkedIn","indeed":"Indeed","naukri":"Naukri"}[site] for site in j["discovered_on"]) + "\n"
        if len((message+item).encode("utf-16-le"))//2 > 3600:
            continue
        message += item
        included.append(j)
    return message, included

def deliver_private_ca(admin, jobs, state, now):
    delivered = state.setdefault("private_ca_jobs", {})
    for key in list(delivered):
        if (timestamp(delivered[key].get("at")) or now) <= now-dt.timedelta(days=30):
            del delivered[key]
    candidates = select_private(jobs, delivered, load_registry())
    message, included = private_ca_digest(candidates)
    if not included:
        print("Private CA alerts: no new matching jobs.")
        return 0
    for j in included:
        delivered[j["key"]] = reservation(j,now)
    save(state)
    try:
        message_id=telegram(admin, message)
    except TelegramRejected:
        for j in included: delivered.pop(j["key"],None)
        save(state)
        return 0
    except RuntimeError:
        print("Private CA digest delivery uncertain; reservations retained.",file=sys.stderr)
        return 0
    for j in included:
        delivered[j["key"]]["status"] = "sent"
        delivered[j["key"]]["message_id"] = message_id
    save(state)
    print(f"Private CA alerts: {len(included)} jobs sent.")
    return len(included)

def select_public(jobs, delivered):
    """Public vacancies are not restricted by the private CA filter."""
    unique = {j["key"]: j for j in jobs}
    return sorted((j for j in unique.values() if not delivery_done(j,delivered)),
                  key=lambda j:j["date"], reverse=True)

def main():
    mode = os.environ.get("MODE", "preview")
    if mode not in {"preview","publish"}:
        raise RuntimeError("Invalid operating mode")
    admin = os.environ.get("TELEGRAM_ADMIN_CHAT_ID","")
    channel = os.environ.get("TELEGRAM_CHAT_ID","")
    if not admin.isdecimal() or not channel or channel == admin:
        raise RuntimeError("Private admin and channel destinations must be distinct")
    now = dt.datetime.now(UTC)
    state = state_store.read_local()
    if mode == "publish":
        public_footer()  # Fail before any reservation if the sharing link is missing.
    cfg = json.loads(Path("config/sources.json").read_text(encoding="utf-8"))
    report={"at":now.isoformat(),"status":"running","published":0,"private":0}
    if mode=="publish":
        system_health.snapshot(report,state,now)
    board_discovery.persist_health(state,now)
    new_leads=board_discovery.load(now)
    retained_leads=board_discovery.merge_leads(state,new_leads,now)
    selected = configured_sources(mode, cfg, state, now)
    if not selected and (mode == "preview" or not state.get("vacancy_queue")):
        if mode=="publish":
            report["status"]="skipped_no_sources_due"
            system_health.record(report,state,now)
        save(state)
        print("Skipped: no sources due for polling and no queued vacancies.")
        return
    poll_key = "preview_source_polls" if mode == "preview" else "source_polls"
    for name, _ in selected:
        state[poll_key][name] = now.isoformat()
    state["jobs"] = {k:v for k,v in state["jobs"].items()
                     if (timestamp(v.get("at")) or now) > now-dt.timedelta(days=30)}
    save(state)
    jobs, errors, notices = [], [], []
    health = state.setdefault("source_health", {}) if mode == "publish" else {}
    for name, getter in selected:
        try:
            batch = getter(now)
            print(f"{name}: {len(batch)} matching jobs.")
            jobs.extend(batch)
            if mode == "publish":
                previous = health.get(name, {})
                if name == "official_careers":
                    notices.extend(official_notices(state,now,previous))
                    health[name] = official_health(state,now,previous)
                else:
                    if previous.get("status") == "error":
                        notices.append(name + ": recovered")
                    boards=state.get("adapter_health",{}).get(name,{})
                    status="partial" if any(b.get("status")!="ok" for b in boards.values()) else "ok"
                    health[name] = {"status":status, "last_attempt":now.isoformat(), "matches":len(batch), "consecutive_failures":0,"boards":boards}
        except Exception as exc:
            error = type(exc).__name__
            errors.append(name + ": " + error)
            if mode == "publish":
                previous = health.get(name, {})
                if name == "official_careers":
                    notices.extend(official_notices(state,now,previous))
                    health[name] = official_health(state,now,previous)
                    health[name]["error"] = error
                else:
                    failures = previous.get("consecutive_failures", 0) + 1
                    health[name] = {"status":"error", "last_attempt":now.isoformat(), "error":error, "consecutive_failures":failures}
                    if failures == 1 or failures == 3 or failures % 12 == 0:
                        notices.append(name + ": " + error + f" ({failures} consecutive failures)")
    if mode == "publish":
        report["errors"]=errors
        system_health.snapshot(report,state,now)
        save(state)
    if mode == "preview" and errors:
        telegram(admin, "Career Agent preview source warning: " + "; ".join(errors))
    if notices:
        report["notices"]=notices
        print("Career Agent source health notices recorded privately.")
    if errors and not jobs and (mode == "preview" or not state.get("vacancy_queue")):
        raise RuntimeError("Source failure and no eligible vacancies")
    unique = {j["key"]:j for j in jobs if is_fresh(j,now)}
    if mode == "publish":
        # Only current, approved employer postings may be sent. Old queue entries
        # cannot bypass verification and remain withheld unless re-observed.
        verified,report["quality"] = quality_control.review(jobs,cfg,state,now)
        system_health.snapshot(report,state,now)
        print(f"Employer provenance gate: {len(verified)} approved; {len(unique)-len(verified)} withheld.")
        board_discovery.annotate(list(verified.values()), retained_leads, now)
        from scripts.public_catalog import update_catalog
        update_catalog(state, verified.values(), cfg, now)
        refresh_queue(state, verified.values(), now)
        unique = {k:j for k,j in verified.items() if k in state["vacancy_queue"]}
        save(state)
    fresh = select_public(unique.values(), state["jobs"])
    print(f"Combined: {len(unique)} matching roles; {len(fresh)} unpublished.")
    if mode == "preview":
        approved=verified_current_jobs(unique.values(),cfg,now)
        leads=retained_leads
        board_discovery.annotate(list(approved.values()),leads,now)
        report=board_discovery.load_report(now)
        matched_count=sum(bool(j.get("discovered_on")) for j in approved.values())
        print(f"Preview gate: {len(approved)} approved employer roles; {len(new_leads)} new board leads; {len(leads)} retained fresh leads; {matched_count} matched employer roles.")
        telegram(admin, f"Private preview: {len(unique)} candidates; {len(approved)} approved employer roles; {len(new_leads)} new job-board leads; {len(leads)} retained fresh leads; {matched_count} matched employer roles. No public posts.")
        if report:
            telegram(admin, "Job-board discovery: "+ "; ".join(f"{site}: {report.get('counts',{}).get(site,0)} leads; {status}" for site,status in report.get("status",{}).items()))
        expansion_health={}
        employer_expansion.collect(now,cfg,expansion_health)
        if expansion_health:
            telegram(admin, system_health.expansion_report(expansion_health))
        counts = {}
        for j in fresh:
            counts[j["source"]] = counts.get(j["source"], 0) + 1
        telegram(admin, "Source counts: " + (", ".join(f"{k}: {v}" for k,v in counts.items()) or "none"))
        sampled = set()
        for j in fresh:
            if j["key"] in approved and private_match_reason(j, load_registry()) and j["source"] not in sampled:
                telegram(admin, "PREVIEW ONLY\n\n"+format_job(j))
                sampled.add(j["source"])
        return
    # Oldest eligible jobs first to reduce expiry losses; bounded batches save
    # API calls and workflow minutes. Any unsent jobs stay in the durable queue.
    oldest = sorted(fresh, key=lambda j:j["date"])
    batches = grouped_public_batches(oldest, public_footer())
    published = 0
    for message, included in batches:
        for j in included:
            state["jobs"][j["key"]] = reservation(j,now)
        save(state)
        system_health.snapshot(report,state,now)
        try:
            message_id=telegram(channel, message, silent=True)
        except TelegramRejected:
            for j in included: state["jobs"].pop(j["key"],None)
            save(state)
            raise
        for j in included:
            state["jobs"][j["key"]]["status"] = "sent"
            state["jobs"][j["key"]]["message_id"] = message_id
        save(state)
        published += len(included)
        report["published"]=published
        system_health.snapshot(report,state,now)
    report["private"]=deliver_private_ca(admin, list(unique.values()), state, now) or 0
    remaining = refresh_queue(state, [], now)
    reconcile_official(state)
    report["status"]="complete_with_source_errors" if errors else "finished"
    system_health.record(report,state,now)
    save(state)
    pending = sum(v["status"]=="pending" for v in state["jobs"].values())
    if pending:
        print(f"Career Agent: {pending} uncertain deliveries; not automatically retried.")
    print(f"Published {published} jobs in {len(batches)} messages; {len(remaining)} queued for remaining delivery.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Avoid raw exception messages containing request URLs or credentials.
        print("Career Agent failed:", type(exc).__name__, file=sys.stderr)
        try:
            telegram(os.environ.get("TELEGRAM_ADMIN_CHAT_ID",""),
                     "Career Agent: run failed. Check GitHub Actions. Public retry disabled for reserved jobs.")
        except Exception:
            pass
        sys.exit(1)
