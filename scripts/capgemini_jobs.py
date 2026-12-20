"""Production polling of the public Capgemini sitemap, with live detail filters."""
import datetime as dt
from scripts import capgemini_preview as reader
from scripts.preview_jobs import timestamp

BOARD = reader.BOARD
SOURCE = "Official Capgemini careers"

def approved(cfg):
    b = cfg.get(BOARD,{})
    return (b.get("enabled") is True and b.get("approved_for_publishing") is True
            and b.get("company") == reader.EMPLOYER
            and b.get("official_careers_evidence") == reader.CAREERS_EVIDENCE)

def valid(job,cfg):
    if not approved(cfg):
        return False
    try:
        ident = reader.canonical_job(job.get("link",""))
        req = job.get("source_job_id")
        return bool(ident and ident == (job.get("link"),req)
                    and job.get("key") == f"official:{BOARD}:{req}"
                    and job.get("source_board") == BOARD and job.get("source") == SOURCE
                    and job.get("company") == reader.EMPLOYER)
    except (TypeError,ValueError,KeyError):
        return False

def collect(now,cfg,health):
    if not approved(cfg):
        return []
    prior = health.get(BOARD,{})
    retry = timestamp(prior.get("retry_after"))
    if retry and retry > now:
        health[BOARD] = {**prior,"status":"cooldown","window_verified":False}
        return []
    cursor = max(0,int(prior.get("cursor",0)))
    status = {"status":"partial","window_verified":False,"last_attempt":now.isoformat(),"cursor":cursor}
    health[BOARD] = status
    report = reader.run(now,"corporate tax",sitemap_only=True,sitemap_offset=cursor,sitemap_limit=12,budget=85)
    status.update(last_status=report["status"],candidates=report.get("sitemap_candidates",0),
                  checked=report.get("checked",0),outcomes=report.get("outcomes",{}))
    if report["status"] == "policy_or_http_failure":
        status.update(status="restricted",http=report.get("http"),retry_after=(now+dt.timedelta(hours=24)).isoformat(),matches=0)
        return []
    if report["status"] == "transport_or_schema_failure" or report.get("sitemap_status"):
        status.update(status="error",reason=report.get("error") or report.get("sitemap_status"),matches=0)
        return []
    jobs = [dict(j,source=SOURCE) for j in report["jobs"]]
    jobs = [j for j in jobs if valid(j,cfg)]
    status.update(cursor=report.get("sitemap_next_offset",cursor),matches=len(jobs))
    return jobs
