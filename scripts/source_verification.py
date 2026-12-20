"""Fail-closed production source provenance gate.

A board's name and a valid HTTPS link alone are not enough. An explicit
reviewed employer-to-board link is required. Every send additionally
requires the vacancy to appear in the current collection of open postings.
"""
from urllib.parse import urlsplit
import re
from scripts.official_careers import OFFICIAL, detail_id
from scripts.delivery_rules import fresh
from scripts.smartrecruiters_jobs import SOURCE as SR_SOURCE, posting_url
from scripts.browser_collection import SOURCE as BROWSER_SOURCE, valid as browser_valid
from scripts.barclays_jobs import SOURCE as BARCLAYS_SOURCE, valid as barclays_valid
from scripts.capgemini_jobs import SOURCE as CAPGEMINI_SOURCE, valid as capgemini_valid
from scripts.crowe_jobs import SOURCE as CROWE_SOURCE, valid as crowe_valid
from scripts.employer_expansion import SOURCE as EXPANSION_SOURCE, valid as expansion_valid

def approved_boards(cfg):
    return [b for b in cfg.get("lever_employers",[])
            if b.get("approved_for_publishing") is True
            and b.get("official_careers_evidence","").startswith("https://")]

def approved_smartrecruiters(cfg):
    return [b for b in cfg.get("smartrecruiters_employers",[]) if b.get("approved_for_publishing") is True and b.get("official_careers_evidence","").startswith("https://")]

def verified_job(job,cfg,now):
    if not fresh(job,now):
        return False
    if job.get("source")==EXPANSION_SOURCE:
        return expansion_valid(job,cfg,now)
    if job.get("source")==CROWE_SOURCE:
        return crowe_valid(job,cfg)
    if job.get("source")==CAPGEMINI_SOURCE:
        return capgemini_valid(job,cfg)
    if job.get("source")==BARCLAYS_SOURCE:
        return barclays_valid(job,cfg)
    if job.get("source")==BROWSER_SOURCE:
        return browser_valid(job,cfg)
    if job.get("source")==SR_SOURCE:
        return any(job.get("source_board")==b["slug"] and job.get("company")==b["company"] and job.get("source_job_id") and posting_url(job.get("link",""),b["slug"],job["source_job_id"]) for b in approved_smartrecruiters(cfg))
    if job.get("source")=="Official employer careers":
        firm=job.get("source_board")
        if firm not in OFFICIAL or not any(b.get("id")==firm and b.get("enabled", True) and b.get("approved_for_publishing") is True for b in cfg.get("official_employers",[])):
            return False
        name,host,prefix=OFFICIAL[firm]
        try:
            u=urlsplit(job.get("link",""))
            return (job.get("company")==name and u.scheme=="https" and u.hostname==host and not u.username and not u.password and u.port in (None,443) and bool(detail_id(job.get("link",""), firm)))
        except ValueError:
            return False
    if job.get("source")!="Employer via Lever":
        return False
    try:
        u=urlsplit(job.get("link",""))
        if u.scheme!="https" or u.hostname not in {"jobs.lever.co","jobs.eu.lever.co"} or u.username or u.password or u.port not in {None,443}:
            return False
    except ValueError:
        return False
    for b in approved_boards(cfg):
        if (job.get("source_board")==b["slug"] and job.get("company")==b["company"]
                and u.path.casefold().startswith("/"+b["slug"].casefold()+"/")
                and len(u.path.strip("/").split("/"))==2):
            return True
    return False

def verified_current_jobs(jobs,cfg,now):
    return {j["key"]:j for j in jobs if verified_job(j,cfg,now)}
