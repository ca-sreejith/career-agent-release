"""Live JobSpy discovery and conservative employer confirmation.

Use upstream public-search collectors, without proxy configuration or
credentials. Data is only a discovery lead, never a trusted vacancy record.
"""
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from scripts.delivery_rules import fresh, IST
from scripts.preview_jobs import timestamp,clean
from scripts.lever_jobs import INDIA

SITES=("linkedin","indeed","naukri")
TERMS=("finance","accountant","chartered accountant","B.Com","M.Com","MBA finance",
       "audit","taxation","CMA","ACCA","company secretary","BBA","banking","credit analyst",
       "financial analyst","accounts payable","accounts receivable","articleship",
       "industrial training","payroll","procurement","management trainee","human resources",
       "business analyst","marketing","sales","compliance","financial reporting","fund accounting",
       "financial planning and analysis","treasury","cost accountant","GST","transfer pricing",
       "risk advisory","internal audit","investment banking","credit underwriting","insurance",
       "reconciliation","order to cash","record to report","procure to pay","financial operations",
       "business development","company secretarial","finance internship","accounts executive","graduate trainee")
LOCATIONS=("India","Kerala, India","India","Kochi, Kerala, India","India","Thiruvananthapuram, Kerala, India")

def search_plan(now):
    slot=int(now.timestamp()//7200)
    return [(TERMS[(slot*4+i)%len(TERMS)],LOCATIONS[(slot+i)%len(LOCATIONS)]) for i in range(4)]
PATH=Path("job-board-leads.json")
STATE=Path("data/publishing-state.json")
# Known access restrictions from preview run 49608833109.
INITIAL_COOLDOWN={"linkedin":"2026-12-16T17:57:42+00:00","indeed":"2026-12-22T17:57:42+00:00"}

def cooldown_until(error,now):
    value=str(error)
    days=7 if re.search(r"\b(?:401|403|406)\b",value) else 1 if re.search(r"\b429\b",value) else 0
    return (now+dt.timedelta(days=days)).isoformat() if days else None

def read_state():
    try:
        state=json.loads(STATE.read_text(encoding="utf-8"))
        return state if isinstance(state,dict) else {}
    except (OSError,ValueError,TypeError):
        return {}

def restrictions(state):
    values=dict(INITIAL_COOLDOWN)
    for site,value in state.get("board_cooldowns",{}).items():
        if site in SITES and timestamp(value) and (not timestamp(values.get(site)) or timestamp(value)>timestamp(values[site])):
            values[site]=value
    recovered=state.get("board_recovered",{})
    return {s:v for s,v in values.items() if not timestamp(recovered.get(s)) or timestamp(recovered[s])<timestamp(v)}

def recovery_sites(state,now):
    return {s for s,v in restrictions(state).items() if timestamp(v)<=now}

def prior_cooldowns(now,state=None):
    state=read_state() if state is None else state
    return {s:v for s,v in restrictions(state).items() if timestamp(v)>now}

def load_report(now):
    try:
        data=json.loads(PATH.read_text(encoding="utf-8"))
        checked=timestamp(data.get("collected_at"))
        if checked and now-dt.timedelta(hours=3)<=checked<=now:
            return data
    except (OSError,ValueError,TypeError,AttributeError):
        pass
    return {}

def persist_health(state,now):
    data=load_report(now)
    if not data:
        return
    cooldowns=restrictions(state)
    for site,value in data.get("cooldowns",{}).items():
        until=timestamp(value)
        if site in SITES and until and now<until<=now+dt.timedelta(days=7):
            cooldowns[site]=value
    for site in data.get("recovered",[]):
        if site in SITES and not (site in cooldowns and timestamp(cooldowns[site])>now):
            cooldowns.pop(site,None)
    state["board_cooldowns"]=cooldowns
    state["board_recovered"]={**state.get("board_recovered",{}),**{s:data["collected_at"] for s in data.get("recovered",[]) if s in SITES}}
    state["board_discovery_status"]={"at":data["collected_at"],"status":data.get("status",{}),"counts":data.get("counts",{}),"attempts":data.get("attempts",{})}

def text(v):
    if v is None or str(v).strip().casefold() in {"nan","nat","none","<na>"}:
        return ""
    return clean(v)

def safe_url(value,site=None):
    try:
        u=urlsplit(text(value))
        host=u.hostname or ""
        if u.scheme!="https" or not host or u.username or u.password or u.port not in (443,None):
            return ""
        domains={"linkedin":"linkedin.com","indeed":"indeed.com","naukri":"naukri.com"}
        if site and (site not in domains or not (host==domains[site] or host.endswith("."+domains[site]))):
            return ""
        if site=="linkedin" and not u.path.startswith("/jobs/view/"):
            return ""
        if site=="naukri" and not u.path.startswith("/job-listings-"):
            return ""
        if site=="indeed" and u.path not in {"/viewjob","/rc/clk","/pagead/clk"}:
            return ""
        return u.geturl()
    except (ValueError,TypeError):
        return ""

def lead(row,now):
    site=text(row.get("site")).casefold()
    if site not in SITES:
        return None
    url=safe_url(row.get("job_url"),site)
    title,company,geo=(text(row.get(k)) for k in ("title","company","location"))
    date=text(row.get("date_posted"))
    if not url or not title or not company or not INDIA.search(geo):
        return None
    if not fresh({"posted_at":date,"date_label":"Posted"},now):
        return None
    return {"site":site,"link":url[:1000],"direct":safe_url(row.get("job_url_direct"))[:1000],
            "title":title[:200],"company":company[:150],"geo":geo[:150],"date":date}

def norm(s):
    return " ".join(re.findall(r"[a-z0-9]+",str(s).casefold()))

def org(s):
    return re.sub(r"\s+(?:private limited|pvt ltd|limited|ltd|llp|india)$","",norm(s)).strip()

def url_identity(s):
    u=urlsplit(s)
    return ((u.hostname or "").removeprefix("www."),u.path.rstrip("/"),u.query)

def city(s):
    value=norm(str(s).split(",")[0])
    return {"bangalore":"bengaluru","cochin":"kochi","trivandrum":"thiruvananthapuram","gurgaon":"gurugram","calicut":"kozhikode","bombay":"mumbai","madras":"chennai"}.get(value,value)

def matched(lead,job,now):
    if not fresh({"posted_at":lead.get("date")},now):
        return False
    if norm(lead.get("title"))!=norm(job.get("title")) or org(lead.get("company"))!=org(job.get("company")):
        return False
    if lead.get("direct") and url_identity(lead["direct"])==url_identity(job["link"]):
        return True
    return bool(city(lead.get("geo")) and city(lead.get("geo"))==city(job.get("geo"))
                and str(lead["date"])[:10]==str(job.get("date"))[:10])

def revalidate(row,now):
    if not isinstance(row,dict):
        return None
    return lead({"site":row.get("site"),"job_url":row.get("link"),
                 "job_url_direct":row.get("direct"),"title":row.get("title"),
                 "company":row.get("company"),"location":row.get("geo"),
                 "date_posted":row.get("date")},now)

def merge_leads(state,new_rows,now):
    """Keep only factual, fresh lead metadata for future employer matching."""
    old=state.get("board_leads",[])
    if not isinstance(old,list):
        old=[]
    found={}
    for row in old+list(new_rows):
        item=revalidate(row,now)
        if item:
            found[(item["site"],item["link"])]=item
    # Bound persistent metadata. Prefer fresher records if capacity is reached.
    rows=sorted(found.values(),key=lambda x:x["date"],reverse=True)[:5000]
    state["board_leads"]=rows
    return rows

def annotate(jobs,rows,now):
    for j in jobs:
        hits={}
        for row in rows:
            valid=revalidate(row,now)
            if valid and matched(valid,j,now):
                hits.setdefault(valid["site"],valid["link"])
        if hits:
            j["discovered_on"]=sorted(hits)
    return jobs

def load(now):
    try:
        payload=json.loads(PATH.read_text(encoding="utf-8"))
        checked=timestamp(payload.get("collected_at"))
        if not checked or not now-dt.timedelta(hours=3)<=checked<=now:
            return []
        rows=payload.get("leads")
        return rows[:500] if isinstance(rows,list) else []
    except (OSError,ValueError,TypeError,AttributeError):
        return []

def classify_error(error,now):
    raw=str(error)
    code=re.search(r"\b(401|403|406|429)\b",raw)
    return (("HTTP "+code.group(1)) if code else "collection error",cooldown_until(raw,now))

def collect_boards(scrape,now,state=None,budget=90,clock=time.monotonic):
    """Separate calls per source; avoid further traffic on failed or recovering sources."""
    state=read_state() if state is None else state
    cooldowns=prior_cooldowns(now,state)
    recovery=recovery_sites(state,now)
    disabled=set(cooldowns)
    report={s:"cooldown after access restriction until "+v for s,v in cooldowns.items()}
    found={}
    recovered=set()
    attempts={s:0 for s in SITES}
    started=clock()
    def snapshot():
        return {"collected_at":now.isoformat(),"leads":list(found.values()),
                "status":dict(report),"counts":{s:sum(x["site"]==s for x in found.values()) for s in SITES},
                "cooldowns":dict(cooldowns),"recovered":sorted(recovered),"attempts":dict(attempts)}
    yield snapshot()
    plan=search_plan(now)
    for index,(term,location) in enumerate(plan):
        # First query touches every available board before expanding any of them.
        for site in SITES:
            if site in disabled or (site in recovery and attempts[site]):
                continue
            if clock()-started>=budget:
                for pending in SITES:
                    if pending not in report:
                        report[pending]="deferred by run time budget"
                yield snapshot()
                return
            attempts[site]+=1
            query,place=("finance","India") if site in recovery else (term,location)
            try:
                df=scrape(site_name=[site],search_term=query,location=place,
                          country_indeed="india",hours_old=168,results_wanted=5 if site in recovery else 30,
                          fetch_description=False,proxies=None,verbose=0,user_agent="CareerAgent/1.0")
                errors=df.attrs.get("errors") or {}
                for row in df.to_dict("records"):
                    item=lead(row,now)
                    if item and item["site"]==site:
                        found[(site,item["link"])]=item
                if errors:
                    reason,until=classify_error(errors.get(site) or next(iter(errors.values())),now)
                    disabled.add(site)
                    if until:
                        cooldowns[site]=until
                    report[site]=reason+"; stopped"+("; cooldown until "+until if until else "")
                else:
                    count=sum(x["site"]==site for x in found.values())
                    if site in recovery and count:
                        recovered.add(site)
                        report[site]="recovery probe returned valid leads"
                    elif site in recovery:
                        report[site]="recovery probe returned no valid leads; access not confirmed"
                    else:
                        report[site]="response processed"
            except Exception as exc:
                disabled.add(site)
                reason,until=classify_error(str(exc),now)
                if until:
                    cooldowns[site]=until
                report[site]=reason+"; stopped"+("; cooldown until "+until if until else "")
            yield snapshot()
    yield snapshot()

def main():
    now=dt.datetime.now(dt.timezone.utc)
    # Until an authorized access method is established, do not repeatedly
    # request restricted search pages. Employer confirmations remain active.
    policy=json.loads(Path("config/sources.json").read_text()).get("board_discovery_policy")
    if policy=="pause_until_permitted":
        data={"collected_at":now.isoformat(),"leads":[],"status":{s:"paused — permitted feed required" for s in SITES},"counts":{s:0 for s in SITES},"attempts":{s:0 for s in SITES}}
        PATH.write_text(json.dumps(data),encoding="utf-8")
        print("Job-board discovery paused: permitted access method required.")
        return
    from jobspy import scrape_jobs
    for data in collect_boards(scrape_jobs,now):
        tmp=PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
        tmp.replace(PATH)
    print("Board leads:",len(data["leads"]),"; source status:",data["status"],"; attempts:",data["attempts"])

if __name__=="__main__":
    main()
