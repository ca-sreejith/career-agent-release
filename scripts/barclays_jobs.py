"""Production adapter for the employer's verified India finance category.

Every returned job is re-observed from the live category and inspected in the
same run. No search engine results, cached detail controls or guessed dates are
accepted. A bounded category scan is explicitly partial coverage.
"""
import datetime as dt
import json
from pathlib import Path
from urllib.error import HTTPError
from scripts import barclays_india_preview as reader
from scripts.preview_jobs import timestamp

BOARD = "barclays_india"
SOURCE = "Official Barclays careers"


def approved(cfg):
    b = cfg.get("barclays_india", {})
    return (b.get("enabled") is True and b.get("approved_for_publishing") is True
            and b.get("company") == "Barclays" and b.get("official_careers_evidence") == reader.FINANCE_INDEX)


def valid(job, cfg):
    if not approved(cfg):
        return False
    try:
        ident = reader.job_id(job.get("link", ""))
        req = job.get("source_job_id")
        return bool(ident and ident == job.get("source_posting_id")
                    and req and reader.REQ.fullmatch(req)
                    and job.get("requisition_id") == req
                    and job.get("key") == "barclays:" + req.casefold()
                    and job.get("source_board") == BOARD and job.get("source") == SOURCE
                    and job.get("company") == "Barclays"
                    and reader.first_party(job["link"]) == job["link"])
    except (TypeError, ValueError, KeyError):
        return False


def collect(now, cfg, health):
    if not approved(cfg):
        return []
    prior = health.get(BOARD, {})
    retry = timestamp(prior.get("retry_after"))
    if retry and retry > now:
        health[BOARD] = {**prior, "status": "cooldown", "window_verified": False}
        return []
    health[BOARD] = {"status": "partial", "window_verified": False, "last_attempt": now.isoformat()}
    try:
        report = reader.preview(now, pages=3, checks=16, finance=True)
    except HTTPError as exc:
        if exc.code in (401, 403, 429):
            health[BOARD].update(status="restricted", http=exc.code, retry_after=(now+dt.timedelta(hours=24)).isoformat())
            return []
        health[BOARD].update(status="error", http=exc.code)
        raise
    except RuntimeError as exc:
        if str(exc) in {"robots_disallowed", "robots_unknown"}:
            health[BOARD].update(status="restricted", reason=str(exc), retry_after=(now+dt.timedelta(hours=24)).isoformat())
            return []
        health[BOARD].update(status="error")
        raise
    except Exception:
        health[BOARD].update(status="error")
        raise
    jobs = []
    for observed in report["jobs"]:
        job = dict(observed, source=SOURCE, source_board=BOARD,
                   source_posting_id=reader.job_id(observed.get("link", "")),
                   source_job_id=observed.get("requisition_id"))
        if valid(job, cfg):
            jobs.append(job)
    health[BOARD].update(pages=report["pages"], candidates=report["cards"],
                         checked=report["checked"], matches=len(jobs), outcomes=report["outcomes"])
    return jobs


if __name__ == "__main__":
    config = json.loads(Path("config/sources.json").read_text())
    state = json.loads(Path("data/publishing-state.json").read_text()) if Path("data/publishing-state.json").exists() else {}
    health = dict(state.get("adapter_health", {}).get(BOARD, {}))
    jobs = collect(dt.datetime.now(dt.timezone.utc), config, health)
    print("BARCLAYS_PRODUCTION_GATE", json.dumps({"matches": len(jobs), "health": health, "sent": 0}, sort_keys=True))
