"""Same-workflow artifact bridge for approved public Big Four browser sources.

The collector runs without Telegram credentials. The publisher accepts only
fresh artifacts from the same run and reviewed employer/requisition mappings.
No search-engine snapshots or independently sampled details enter this path.
"""
import datetime as dt
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from scripts.preview_jobs import timestamp
from scripts.public_big4 import PORTALS,listing_link,requisition_id

PATH=Path("big4-current.json")
SOURCE="Official employer browser careers"
ALLOWED={"pwc_ac","pwc_india_public","pwc_sdc","kpmg_kgs_public","kpmg_kdn_public","kpmg_india"}

def approved(cfg):
    return {b["id"]:b for b in cfg.get("public_big4_employers",[]) if b.get("id") in ALLOWED
            and b.get("enabled") is True and b.get("approved_for_publishing") is True
            and b.get("official_careers_evidence","").startswith("https://")}

def recovery_boards(cfg):
    """Official association known; vacancy extraction not yet approved."""
    return {b["id"]:b for b in cfg.get("public_big4_employers",[])
            if b.get("id") in PORTALS and b.get("recovery_probe") is True
            and b.get("enabled") is False and b.get("approved_for_publishing") is False
            and b.get("official_careers_evidence","").startswith("https://")}

def recovery_plan(cfg,prior,now):
    """At most one extra bounded check; never reattempt within 24h."""
    boards=recovery_boards(cfg)
    due=[]
    reports={}
    for portal,board in boards.items():
        before=timestamp(board.get("recovery_not_before"))
        old=prior.get(portal,{})
        last=timestamp(old.get("last_attempt"))
        retry=timestamp(old.get("retry_after"))
        dates=[x for x in (before,retry,last+dt.timedelta(hours=24) if last else None) if x]
        if portal=="pwc_india_public" and board.get("crosscheck_workday") is True:
            # The older standalone Workday recovery and its cooldown still
            # constrain the paired route across deployments.
            sibling=next((b for b in cfg.get("public_big4_employers",[]) if b.get("id")=="pwc_workday_public"),{})
            old_workday=prior.get("pwc_workday_public",{})
            previous_attempt=timestamp(old_workday.get("last_attempt"))
            dates.extend(x for x in (timestamp(sibling.get("recovery_not_before")),
                       timestamp(old_workday.get("retry_after")),
                       previous_attempt+dt.timedelta(hours=24) if previous_attempt else None) if x)
        next_at=max(dates) if dates else None
        reports[portal]={**{k:old.get(k) for k in ("last_attempt","last_status","candidates","checked","matches","advertised_open_jobs","workday_links","workday_checked","pair_outcomes","workday_restriction")},
                         "status":"recovery_cooldown" if next_at and next_at>now else "recovery_waiting",
                         "retry_after":next_at.isoformat() if next_at else None}
        if not next_at or next_at<=now:
            # One paired attempt takes precedence once due; its 24-hour
            # cooldown still leaves the other routes their ordinary slots.
            priority=0 if portal=="pwc_india_public" and board.get("crosscheck_workday") is True else 1
            due.append((priority,last or dt.datetime.min.replace(tzinfo=dt.timezone.utc),portal))
    return (min(due)[2] if due else None), reports

def valid(job,cfg):
    portal=job.get("source_board")
    if portal not in approved(cfg):
        return False
    try:
        ident=requisition_id(portal,job.get("link",""))
        if portal=="pwc_india_public" and approved(cfg)[portal].get("crosscheck_workday") is True:
            if job.get("date_evidence")!="workday_original_posting_date" or requisition_id("pwc_workday_public",job.get("verified_workday_url",""))!=ident:
                return False
        return bool(ident and job.get("source")==SOURCE and job.get("company")==PORTALS[portal][0]
                    and job.get("source_job_id")==ident and job.get("key")=="public_big4:"+portal+":"+ident
                    and listing_link(portal,job["link"])==job["link"])
    except (ValueError,TypeError,KeyError):
        return False

def collect(now,cfg,health):
    boards=approved(cfg)
    previous=dict(health)
    health.clear()
    health.update({k:{**previous.get(k,{}),"status":"artifact_missing"} for k in boards})
    health.update({k:{**previous.get(k,{}),"status":"recovery_artifact_missing"} for k in recovery_boards(cfg)})
    if not boards:
        return []
    try:
        payload=json.loads(PATH.read_text(encoding="utf-8"))
        at=timestamp(payload.get("at"))
        if not at or not now-dt.timedelta(minutes=25)<=at<=now:
            raise ValueError("stale browser artifact")
        results=payload["results"]
        if not isinstance(results,dict):
            raise ValueError("invalid browser artifact")
    except (OSError,ValueError,TypeError,KeyError):
        raise RuntimeError("Missing or invalid current Big Four browser artifact") from None
    jobs={}
    for portal in recovery_boards(cfg):
        report=results.get(portal) or {**previous.get(portal,{}),"status":"recovery_artifact_missing"}
        # Diagnostics only, never pass recovery candidates to delivery.
        health[portal]={k:report.get(k) for k in ("status","last_attempt","last_status","retry_after","candidates","checked","matches","advertised_open_jobs","workday_links","workday_checked","pair_outcomes","workday_restriction")}
        health[portal]["window_verified"]=False
    for portal in boards:
        report=results.get(portal,{})
        status=report.get("status","not_collected")
        health[portal]={"status":"partial" if status=="validated" else status,
                        "retry_after":report.get("retry_after"),
                        "candidates":report.get("candidates",0),"checked":report.get("details",0),
                        "matches":report.get("matches",0),"window_verified":False}
        if status!="validated":
            continue
        for job in report.get("jobs",[]):
            if valid(job,cfg):
                jobs[job["key"]]=job
    return list(jobs.values())

def main():
    cfg=json.loads(Path("config/sources.json").read_text())
    now=dt.datetime.now(dt.timezone.utc)
    boards=approved(cfg)
    results={}
    try:
        state=json.loads(Path("data/publishing-state.json").read_text())
        prior=state.get("adapter_health",{}).get("browser_big4",{})
    except (OSError,ValueError,TypeError,AttributeError):
        state={}
        prior={}
    selected,reports=recovery_plan(cfg,prior,now)
    last_poll=timestamp(state.get("source_polls",{}).get("browser_big4"))
    # The publish step persists recovery cooldowns only when this source is due.
    if os.getenv("MODE")!="publish" or last_poll and now-last_poll<dt.timedelta(minutes=118):
        selected=None
    results.update(reports)
    if boards or selected:
        from playwright.sync_api import sync_playwright
        from scripts.browser_big4 import probe,BLOCK_CODES
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            blocked=set()
            for portal in boards:
                retry=timestamp(prior.get(portal,{}).get("retry_after"))
                if retry and retry>now:
                    results[portal]={"status":"cooldown","retry_after":retry.isoformat()}
                    continue
                host=urlsplit(PORTALS[portal][1]).hostname
                if host in blocked:
                    results[portal]={"status":"skipped_shared_host_restriction"}
                    continue
                r=probe(browser,portal,now,limit=12,emit_jobs=True,crosscheck_workday=boards[portal].get("crosscheck_workday") is True)
                restricted=(r["status"] in {"access_restricted","robots_disallowed","access_or_navigation_failed"}
                            or r.get("http") in BLOCK_CODES or r.get("navigation_http") in BLOCK_CODES)
                if restricted:
                    blocked.add(host)
                    r["retry_after"]=(now+dt.timedelta(hours=24)).isoformat()
                jobs=[dict(j,source=SOURCE) for j in r.pop("jobs",[])] if r["status"]=="validated" else []
                results[portal]={k:r.get(k) for k in ("status","candidates","details","matches","window_verified","retry_after")}
                results[portal]["jobs"]=jobs
                print("BROWSER_COLLECTION",portal,results[portal]["status"],len(jobs),flush=True)
            if selected:
                host=urlsplit(PORTALS[selected][1]).hostname
                if host in blocked:
                    results[selected].update(status="recovery_shared_host_restricted",
                                             retry_after=(now+dt.timedelta(hours=24)).isoformat())
                else:
                    report=probe(browser,selected,now,limit=4,emit_jobs=False,
                                 crosscheck_workday=recovery_boards(cfg)[selected].get("crosscheck_workday") is True)
                    results[selected]={"status":"recovery_sample_verified" if report["status"]=="validated" else "recovery_not_verified",
                        "last_status":report["status"],"last_attempt":now.isoformat(),
                        "retry_after":(now+dt.timedelta(hours=24)).isoformat(),
                        "candidates":report["candidates"],"checked":report["details"],
                        "matches":report["matches"],"advertised_open_jobs":report.get("advertised_open_jobs"),"window_verified":False,
                        **{k:report.get(k) for k in ("workday_links","workday_checked","pair_outcomes","workday_restriction")}}
                    print("BROWSER_RECOVERY",json.dumps({k:v for k,v in report.items() if k!="jobs"},ensure_ascii=False),flush=True)
            browser.close()
    PATH.write_text(json.dumps({"at":now.isoformat(),"results":results}),encoding="utf-8")

if __name__=="__main__":
    main()
