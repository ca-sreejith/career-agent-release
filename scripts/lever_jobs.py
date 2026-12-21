"""Direct employer public Lever postings; preview factual metadata, not descriptions."""
import datetime as dt
import hashlib
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from scripts.preview_jobs import ROLE, QUAL, clean, timestamp
from scripts.delivery_rules import required_ca, commerce_match, experience_text
from scripts.employer_qualifications import classify
from scripts.youth4work import EXTRA_ROLE, FEE
from scripts.salary import lever_salary

INDIA = re.compile(r"\b(?:india|kerala|kochi|cochin|trivandrum|thiruvananthapuram|kollam|kozhikode|calicut|bengaluru|bangalore|mumbai|pune|chennai|hyderabad|gurugram|gurgaon|noida|delhi|kolkata|ahmedabad|jaipur|karnataka|telangana|tamil nadu|maharashtra)\b",re.I)

DEPARTMENT = re.compile(r"\b(?:finance|financial|accounting|audit|taxation|treasury|payroll|procurement|human resources|marketing|sales|compliance)\b", re.I)
GENERIC = re.compile(r"\b(?:analyst|associate|assistant|executive|specialist|trainee|intern|officer|manager|coordinator|controller)\b", re.I)
TECHNICAL = re.compile(r"\b(?:software|developer|engineer|architect|programmer|designer|security engineer|IT support)\b", re.I)

def normalise(row, board, now):
    if row.get("active") is False or str(row.get("status","open")).casefold() not in {"open","active","published"}:
        return None
    title = clean(row.get("text"))
    cat = row.get("categories") or {}
    location = clean(cat.get("location"))
    all_locations = cat.get("allLocations") or []
    if not location or not INDIA.search(location):
        location = next((clean(x) for x in all_locations if INDIA.search(clean(x))), "")
    department = " ".join(clean(cat.get(k)) for k in ("department","team"))
    matched = ROLE.search(title) or EXTRA_ROLE.search(title) or (GENERIC.search(title) and DEPARTMENT.search(department))
    if not location or not title:
        return None
    link = clean(row.get("hostedUrl"))
    u = urlsplit(link)
    if u.scheme != "https" or u.hostname not in {"jobs.lever.co","jobs.eu.lever.co"} or not u.path.casefold().startswith("/"+board["slug"].casefold()+"/") or u.username or u.password:
        return None
    body = clean(row.get("descriptionPlain")) + " " + clean(row.get("additionalPlain")) + " " + " ".join(clean(x.get("content")) for x in (row.get("lists") or []) if isinstance(x,dict))
    raw="\n".join([str(row.get("description") or row.get("descriptionPlain") or ""),str(row.get("additional") or row.get("additionalPlain") or "")]+[str(x.get("text",""))+"\n"+str(x.get("content","")) for x in (row.get("lists") or []) if isinstance(x,dict)])
    eligibility=classify(title,raw)
    if not eligibility["qualifications"]:
        return None
    if FEE.search(body):
        return None
    company = board["company"]
    posted = timestamp(row.get("createdAt"))
    if not posted or posted > now or posted < now-dt.timedelta(days=7):
        return None
    key = hashlib.sha256((title.casefold()+"|"+company.casefold()+"|"+location.casefold()).encode()).hexdigest()
    parts=u.path.strip("/").split("/")
    if len(parts)!=2 or (row.get("id") and str(row["id"])!=parts[1]):
        return None
    return dict(key="lever:"+board["slug"].casefold()+":"+parts[1],legacy_key=key,source_job_id=parts[1],title=title[:200],company=company,geo=location[:150],department=department[:150],
                date=posted.date().isoformat(),posted_at=posted.isoformat(),date_label="Posted",
                ca_required=eligibility["ca_required"],
                link=link,qualifications=eligibility["qualifications"],
                eligibility_requirements=eligibility["eligibility_requirements"],eligibility_fingerprint=eligibility["eligibility_fingerprint"],
                level=experience_text(raw),kind=clean(cat.get("commitment")) or "Not stated",
                salary_display=lever_salary(row),source="Employer via Lever",source_board=board["slug"],remote=clean(row.get("workplaceType")).casefold()=="remote")

def collect(now, boards, health=None):
    health={} if health is None else health
    jobs, failures = [], []
    for board in boards:
        try:
            if not re.fullmatch(r"[a-zA-Z0-9_-]+",board["slug"]):
                raise ValueError("Invalid board")
            url = "https://api.lever.co/v0/postings/"+board["slug"]+"?mode=json"
            req = Request(url,headers={"Accept":"application/json","User-Agent":"CareerAgent/0.4"})
            with urlopen(req,timeout=12) as resp:
                rows = json.load(resp)
            if not isinstance(rows,list):
                raise ValueError("Unexpected Lever response")
            matched = [j for row in rows if (j := normalise(row,board,now))]
            jobs.extend(matched)
            health[board["slug"]]={"status":"ok","open_postings":len(rows),"matches":len(matched)}
            print(f"Lever {board['slug']}: {len(matched)} matches from {len(rows)} open postings.")
        except (OSError,ValueError,TypeError,AttributeError) as exc:
            health[board["slug"]]={"status":"error","error":type(exc).__name__}
            failures.append(board["slug"]+":"+type(exc).__name__)
        time.sleep(1.2)
    if failures:
        print("Lever board warnings: "+"; ".join(failures))
    if failures and len(failures)==len(boards):
        raise RuntimeError("All Lever boards failed")
    return jobs
