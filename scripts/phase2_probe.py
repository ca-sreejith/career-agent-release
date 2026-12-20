"""One bounded, parallel read-only public-portal check."""
import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from scripts.browser_collection import recovery_boards
from scripts.public_big4 import collect_one,PORTALS

def main():
    now=dt.datetime.now(dt.timezone.utc)
    cfg=json.loads(Path("config/sources.json").read_text())
    recovery=set(recovery_boards(cfg))
    # Recovery probes are scheduled by production with persistent cooldowns;
    # a code push must not repeat an already restricted source.
    # Same-origin portals are deliberately checked sequentially.
    groups=[["pwc_india_public","pwc_sdc"],["pwc_ac"],["kpmg_india"],["kpmg_kgs_public","kpmg_kdn_public"]]
    def run(group):
        reports=[]
        for portal in group:
            if portal in recovery:
                reports.append({"portal":portal,"status":"scheduled_recovery_only","jobs":[]})
                # Do not probe another portal on this same restricted host.
                break
            report=collect_one(portal,now)
            reports.append(report)
            if report.get("http") in (401,403,429):
                break
        return reports
    with ThreadPoolExecutor(max_workers=3) as pool:
        for reports in pool.map(run,groups):
            for report in reports:
                jobs=report.pop("jobs")
                print("PHASE2_RESULT",json.dumps({**report,"matches":len(jobs),"sample":[{k:j[k] for k in ("title","company","date","qualifications","link")} for j in jobs[:2]]},ensure_ascii=False))
if __name__=="__main__":
    main()
