"""Fail-closed checks over CURRENT employer listings, and bounded audit state.
No raw job descriptions or aggregator links are persisted in quarantine.
"""
import datetime as dt
import hashlib
from collections import Counter
from scripts.delivery_rules import fresh, url_fingerprint, TECH_TITLE
from scripts.priority_jobs import FINANCE_ROLE
from scripts.source_verification import verified_job
from scripts.preview_jobs import timestamp

def tier(job):
    source=job.get("source")
    if source in {"Official employer careers","Official employer browser careers","Official Barclays careers","Official Capgemini careers","Official Crowe careers","Official expansion careers"}:
        return "A"
    if source in {"Employer via Lever","Employer via SmartRecruiters"}:
        return "B"
    if source in {"Jobicy","Himalayas","LinkedIn","Indeed","Naukri","Youth4Work"}:
        return "C"
    return "D"

def review(jobs,cfg,state,now):
    quarantine=state.setdefault("quality_quarantine",{})
    for key,entry in list(quarantine.items()):
        expiry=timestamp(entry.get("expires"))
        if not expiry or expiry<=now:
            del quarantine[key]
    results={}
    seen_urls=set()
    counts=Counter(collected=len(jobs))
    for job in sorted(jobs,key=tier):
        fp=url_fingerprint(job)
        ident=hashlib.sha256(str(job.get("key") or fp or "unknown").encode()).hexdigest()
        reason=None
        if not fresh(job,now):
            reason="freshness_or_expiry"
        elif not verified_job(job,cfg,now) or not fp:
            reason="unapproved_or_invalid_source"
        elif TECH_TITLE.search(job.get("title","")) and not (FINANCE_ROLE.search(job.get("title","")) and any(r.get("condition") in {"required","required_all","alternative"} for r in job.get("eligibility_requirements",[]))):
            reason="technical_role_not_verified_as_commerce"
        elif not job.get("qualifications") or not job.get("title") or not job.get("geo"):
            reason="ambiguous_eligibility"
        elif job.get("status") and str(job["status"]).casefold() not in {"active","open","published"}:
            reason="closed_or_unknown_status"
        if reason:
            counts[reason]+=1
            first=quarantine.get(ident,{}).get("first",now.isoformat())
            expiry=timestamp(job.get("posted_at") or job.get("date"))
            expiry=min(now+dt.timedelta(days=7),expiry+dt.timedelta(days=7,hours=24)) if expiry else timestamp(first)+dt.timedelta(days=7)
            if expiry>now:
                quarantine[ident]={"reason":reason,"tier":tier(job),"first":first,"expires":expiry.isoformat()}
            continue
        quarantine.pop(ident,None)
        if job["key"] in results or fp in seen_urls:
            counts["duplicates"]+=1
            continue
        results[job["key"]]=job
        seen_urls.add(fp)
        counts["tier_"+tier(job)]+=1
    # Bound approximate transient failure metadata independently of delivery state.
    if len(quarantine)>3000:
        for key in sorted(quarantine,key=lambda k:quarantine[k]["first"])[:-3000]:
            del quarantine[key]
    counts["passed"]=len(results)
    counts["quarantined"]=len(quarantine)
    return results,dict(counts)
