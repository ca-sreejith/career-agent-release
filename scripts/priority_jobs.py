"""Target-employer tagging and private CA alert selection; no network calls."""
import re
import json
from pathlib import Path
from functools import lru_cache
from scripts.delivery_rules import delivery_done

REGISTRY = Path("config/professional_firms.json")
WATCHLIST = Path("config/employer_watchlist.json")
CA = re.compile(r"\bchartered accountants?\b|\b(?:semi[-\s]+qualified|part[-\s]+qualified|newly[-\s]+qualified|qualified|fresher)\s+CAs?\b|\bCA\s*[- ]?\s*(?:qualified|intermediate|inter|finalist|final|fresher|semi[-\s]+qualified|part[-\s]+qualified|student|pass(?:ed)?)\b",re.I)
TRAINING = re.compile(r"\b(?:articleship|article assistant|article trainee|industrial training|industrial trainee|ca intern)\b",re.I)
TECH = re.compile(r"\b(?:software engineer|software developer|programmer|solution architect|data engineer|devops)\b",re.I)
BIG4 = {"deloitte","pwc","ey","kpmg"}

def canonical(name):
    value = str(name or "").casefold().replace("&"," and ")
    value = re.sub(r"[^a-z0-9]+"," ",value)
    value = re.sub(r"\b(?:private limited|pvt ltd|llp|limited|ltd)\s*$","",value)
    return " ".join(value.split())

@lru_cache(maxsize=1)
def load_registry():
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    watch = json.loads(WATCHLIST.read_text(encoding="utf-8"))
    index = {}
    def index_entry(entry):
        for name in [entry["name"], *entry.get("aliases",[])]:
            index.setdefault(canonical(name),entry)
    for entry in registry:
        index_entry(entry)
    # Only explicit alias relationships; do not collapse distinct subsidiaries or
    # similarly named firms (e.g. Lodha & Co. vs Lodha Developers).
    alias_map = {
        "Baker Tilly ASA India":"Baker Tilly", "RSM US India":"RSM",
        "BDO RISE":"BDO", "Grant Thornton INDUS":"Grant Thornton",
        "BDO Deal Advisory":"BDO", "Grant Thornton Deal Advisory":"Grant Thornton",
        "EY Strategy and Transactions":"EY", "Monitor Deloitte":"Deloitte",
        "Deloitte Financial Advisory":"Deloitte", "KPMG Deal Advisory":"KPMG",
        "PwC Deals":"PwC", "EY GDS Kochi":"EY", "KPMG Global Services Kochi":"KPMG",
        "State Street India":"State Street", "Northern Trust India":"Northern Trust",
        "National Buildings Construction Corporation (NBCC)":"NBCC",
        "V-Guard Industries":"V-Guard", "Amazon India":"Amazon",
    }
    for group in watch["groups"]:
        category = group["category"]
        for name in group["employers"]:
            target = alias_map.get(name,name)
            entry = index.get(canonical(target))
            if entry is None:
                key = canonical(target)
                entry = {"id":"watch_"+key.replace(" ","_"),"name":target,
                         "aliases":[],"urls":[],"adapter":"research","publish":False}
                if category in {"Energy PSUs","Industrial PSUs","Infrastructure PSUs","Kerala public employers"}:
                    entry["category"] = "psu"
                elif category in {"Big Four","National CA firms","Tax and transfer pricing","Strategy consulting","Deals and restructuring","International accounting","Kerala CA firms"}:
                    entry["category"] = "professional_services"
                else:
                    entry["category"] = "corporate"
                registry.append(entry)
                index_entry(entry)
            entry.setdefault("watchlist_categories",[])
            if category not in entry["watchlist_categories"]:
                entry["watchlist_categories"].append(category)
            if canonical(name) != canonical(entry["name"]) and name not in entry["aliases"]:
                entry["aliases"].append(name)
                index_entry(entry)
            if category.startswith("Kerala"):
                entry["kerala_watchlist"] = True
    extra_aliases = {
        "State Bank of India":["SBI"],"Reserve Bank of India":["RBI"],
        "Hindustan Petroleum":["HPCL","Hindustan Petroleum Corporation"],
        "Power Grid Corporation":["POWERGRID","Power Grid Corporation of India"],
        "Power Finance Corporation":["PFC"],"Hindustan Unilever":["HUL"],
        "Larsen & Toubro":["L&T"],"Boston Consulting Group (BCG)":["BCG","Boston Consulting Group"],
        "JPMorgan Chase":["JP Morgan","J.P. Morgan","JPMorgan"],
        "Bharat Heavy Electricals (BHEL)":["BHEL","Bharat Heavy Electricals"],
        "Steel Authority of India (SAIL)":["SAIL","Steel Authority of India"],
        "National Aluminium Company (NALCO)":["NALCO","National Aluminium Company"],
        "Hindustan Aeronautics (HAL)":["HAL","Hindustan Aeronautics"],
        "Bharat Electronics (BEL)":["BEL","Bharat Electronics"],
        "National Highways Authority of India":["NHAI"],
        "Kerala State Electricity Board":["KSEB"],
        "Kerala State Financial Enterprises":["KSFE"],
        "Cochin International Airport":["CIAL"],
        "Kerala Infrastructure Investment Fund Board":["KIIFB"],
        "Tata Motors group":["Tata Motors"],
        "Reliance Industries":["RIL"],
        "Clear (ClearTax)":["ClearTax"],
        "Eternal (Zomato and Blinkit)":["Eternal"],
    }
    for name, aliases in extra_aliases.items():
        entry = index.get(canonical(name))
        if entry:
            for alias in aliases:
                if canonical(alias) not in index or index[canonical(alias)] is entry:
                    if alias not in entry["aliases"]:
                        entry["aliases"].append(alias)
            index_entry(entry)
    for tier,names in enumerate(watch["priority_tiers"],1):
        for name in names:
            entry = index.get(canonical(name))
            if entry:
                entry["priority_tier"] = min(tier,entry.get("priority_tier",tier))
    return registry


def employer_match(company, registry):
    key = canonical(company)
    if not key:
        return None
    for employer in registry:
        if key in {canonical(x) for x in [employer["name"],*employer.get("aliases",[])]}:
            return employer
    return None

def ca_match(job):
    title = job.get("title","")
    if TRAINING.search(title) or TECH.search(title):
        return False
    return "CA" in job.get("qualifications",[]) or bool(CA.search(title))

# Strong finance signals only; generic "business analyst" or "consultant" alone
# is too broad without a qualification mention.
FINANCE_ROLE = re.compile(r"\b(?:audit(?:or|ing)?|assurance|tax(?:ation)?|gst|transfer pricing|tp associate|financial|finance|fp\s*&\s*a|treasury|credit (?:analyst|manager|officer|research|risk|underwriting)|equity research|sector analyst|ratings? analyst|valuation|financial modelling|due diligence|fdd|transaction advisory|deal advisory|m\s*&\s*a|forensic (?:accounting|associate|audit)|fund account(?:ant|ing)|product control|accountant|accounting|accounts (?:payable|receivable|executive)|controller|controllership|risk advisory)\b",re.I)
ERP = re.compile(r"\b(?:ERP|SAP|Oracle Fusion|Dynamics 365|S/4HANA|Workday)\b.{0,45}\b(?:implementation|implementer|functional consultant|technical consultant|configuration|developer)\b|\b(?:implementation|functional consultant|technical consultant)\b.{0,45}\b(?:ERP|SAP|Oracle Fusion|Dynamics 365|S/4HANA|Workday)\b",re.I)

def private_match_reason(job, registry):
    title = job.get("title","")
    if job.get("source") not in {"Official employer careers","Official employer browser careers","Employer via Lever","Employer via Greenhouse","Employer via SmartRecruiters"} and (TRAINING.search(title) or TECH.search(title) or ERP.search(title)):
        return ""
    if job.get("ca_required") is True:
        return "CA qualification required in available listing data; confirm eligibility"
    return ""

def ca_rank(job, registry):
    title = job.get("title","")
    early = bool(re.search(r"\b(?:semi[-\s]+qualified|part[-\s]+qualified|finalist|fresher|newly[-\s]+qualified|graduate|junior|associate|entry[-\s]+level|CA\s+inter)\b",title+" "+job.get("level",""),re.I))
    employer = employer_match(job.get("company"),registry)
    tier = employer.get("priority_tier",5) if employer else 6
    kerala = bool(re.search(r"\b(?:kerala|kochi|cochin|kollam|trivandrum|thiruvananthapuram|kozhikode|calicut|thrissur|kottayam|palakkad|kannur|alappuzha|malappuram)\b",job.get("geo",""),re.I))
    return (ca_match(job),6-tier,early,kerala,job.get("date",""))

def employer_tags(job, registry):
    firm = employer_match(job.get("company"),registry)
    if not firm:
        return []
    tag = "#"+ "".join(re.findall(r"[A-Za-z0-9]+",firm["name"]))
    tags = ["#PriorityEmployer",tag]
    if firm["id"] in BIG4:
        tags.append("#Big4")
    if firm.get("category") == "professional_services":
        tags.append("#ProfessionalServices")
    if firm.get("category") == "psu":
        tags.append("#PSUJobs")
    return tags

def select_private(jobs, delivered, registry, limit=10):
    candidates = {j["key"]:j for j in jobs if private_match_reason(j, registry) and not delivery_done(j,delivered)}
    return sorted(candidates.values(),key=lambda j:ca_rank(j,registry),reverse=True)[:limit]
