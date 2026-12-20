"""Production Crowe India collector using live public index and sitemap membership."""
import datetime as dt
from urllib.error import HTTPError
from scripts import crowe_india_preview as reader
from scripts.preview_jobs import timestamp
BOARD="crowe_india"
SOURCE="Official Crowe careers"
COMPANY="Crowe Capability Center India"

def approved(cfg):
    b=cfg.get(BOARD,{})
    return b.get("enabled") is True and b.get("approved_for_publishing") is True and b.get("company")==COMPANY and b.get("official_careers_evidence")==reader.INDEX

def valid(job,cfg):
    if not approved(cfg):
        return False
    try:
        from urllib.parse import urlsplit
        from scripts.delivery_rules import fresh
        page=reader.canonical_url(job.get("link",""),{reader.HOST})
        match=reader.DETAIL.fullmatch(urlsplit(page).path) if page and not urlsplit(page).query else None
        req=job.get("source_job_id")
        return bool(match and page==job["link"] and req=="R-"+(match["id"] or match["phenom"])
                    and job.get("company")==COMPANY and job.get("source")==SOURCE
                    and job.get("source_board")==BOARD and job.get("key")==f"official:{BOARD}:{req}"
                    and timestamp(job.get("source_detail_date")) and timestamp(job.get("source_index_date"))
                    and job.get("posted_at")==min(timestamp(job["source_detail_date"]).date(),timestamp(job["source_index_date"]).date()).isoformat())
    except (KeyError,TypeError,ValueError):
        return False

def collect(now,cfg,health):
    if not approved(cfg): return []
    prior=health.get(BOARD,{})
    retry=timestamp(prior.get("retry_after"))
    if retry and retry>now:
        health[BOARD]={**prior,"status":"cooldown","window_verified":False}
        return []
    cursor=max(0,int(prior.get("cursor",0)))
    status={"status":"partial","window_verified":False,"last_attempt":now.isoformat(),"cursor":cursor}
    health[BOARD]=status
    try:
        report=reader.run(now,pages=18,detail_limit=16,cursor=cursor)
    except HTTPError as exc:
        if exc.code in (401,403,429):
            status.update(status="restricted",http=exc.code,retry_after=(now+dt.timedelta(hours=24)).isoformat())
            return []
        status.update(status="error",http=exc.code)
        raise
    except RuntimeError as exc:
        if str(exc) in {"Crowe robots unavailable","Crowe URL disallowed by robots"}:
            status.update(status="restricted",retry_after=(now+dt.timedelta(hours=24)).isoformat())
            return []
        status.update(status="error")
        raise
    except Exception:
        status.update(status="error")
        raise
    jobs=[dict(j,source=SOURCE) for j in report["jobs"]]
    jobs=[j for j in jobs if valid(j,cfg)]
    status.update(cursor=report["next_cursor"],candidates=report["recent_india_cards"],checked=report["details_checked"],pages=report["pages_checked"],matches=len(jobs),outcomes=report["outcomes"])
    return jobs
