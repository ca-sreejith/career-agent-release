"""A public-safe catalog projection. No delivery ledgers, tokens or raw descriptions.
Website hosting is deliberately separate from this private runtime update.
"""
import datetime as dt
import json
from pathlib import Path
from scripts.delivery_rules import fresh
from scripts.source_verification import verified_job

def public_row(job, cfg, now):
    if not fresh(job, now) or not verified_job(job, cfg, now):
        return None
    from scripts.publish_jobs import display_title, display_location, display_source, experience_category
    return {"title":display_title(job),"company":str(job["company"]), "location":display_location(job),
            "date":str(job["date"]), "posted_at":str(job.get("posted_at") or job["date"]),
            "expires_at":str(job.get("expires_at") or ""),
            "qualifications":[str(x) for x in job.get("qualifications",[])],
            "experience":str(job.get("level") or "Not confirmed"),
            "category":experience_category(job).lstrip("#"),"source":display_source(job),
            "link":str(job["link"]), "last_verified":now.isoformat()}

def update_catalog(state, jobs, cfg, now):
    """Only retain current approved, reverified public facts; no unverified backlog."""
    catalog={}
    for job in jobs:
        row=public_row(job,cfg,now)
        if row:
            catalog[job["key"]]=row
    # Keep only the current observation, not a claim that other jobs expired.
    state["public_catalog"]={"generated_at":now.isoformat(),"jobs":list(catalog.values())}

def export_catalog(state, destination, now):
    """Write only a fixed public schema; never serialize the whole runtime state."""
    from scripts.preview_jobs import timestamp
    from urllib.parse import urlsplit
    source=state.get("public_catalog",{})
    generated=timestamp(source.get("generated_at"))
    rows=[]
    fields=("title","company","location","date","posted_at","expires_at","qualifications","experience","category","source","link","last_verified")
    if generated and dt.timedelta()<=now-generated<=dt.timedelta(hours=24):
        for row in source.get("jobs",[]):
            verified=timestamp(row.get("last_verified"))
            try: u=urlsplit(row.get("link",""))
            except ValueError: continue
            if not verified or not dt.timedelta()<=now-verified<=dt.timedelta(hours=24) or not fresh(row,now) or u.scheme!="https" or not u.hostname or u.username or u.password: continue
            rows.append({k:row[k] for k in fields if k in row})
    destination=Path(destination)
    destination.write_text(json.dumps({"generated_at":source.get("generated_at"),"jobs":rows},ensure_ascii=False),encoding="utf-8")
