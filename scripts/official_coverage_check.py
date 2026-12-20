"""Read-only smoke/coverage check. No Telegram sends or production-state writes."""
import datetime as dt
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urljoin,urlsplit,parse_qs
from urllib.robotparser import RobotFileParser

from scripts import official_careers as oc
from scripts.recent_official import probe_ey_dates
from scripts.public_big4 import Anchors
from scripts.structured_jobs import canonical_url, extract, normalise

YELLO_HOST = "eyglobal.yello.co"
YELLO_BOARD = "c1riT--B2O-KySgYWsZO1Q"
YELLO_INDEX = f"https://{YELLO_HOST}/job_boards/{YELLO_BOARD}?locale=en"


def early_links(markup):
    parser = Anchors()
    parser.feed(markup)
    out = {}
    for href,title in parser.links:
        link = canonical_url(urljoin(YELLO_INDEX, href), {YELLO_HOST})
        if not link or not title:
            continue
        p = urlsplit(link)
        if re.fullmatch(r"/jobs/[A-Za-z0-9_-]+/?", p.path) and parse_qs(p.query) == {"job_board_id":[YELLO_BOARD]}:
            out[link] = title
    return out


def probe_early(now):
    """Officially linked, global early-career board; preview diagnostics only.

    Never infer dates or India location from relative labels, and do not post any
    jobs from this portal even if structured public details are available.
    """
    report = {"portal":"ey_early_careers", "status":"error", "candidates":0, "checked":0, "verified":0,
              "publish":False, "scope":"global_index_india_details_only"}
    deadline = time.monotonic()+25
    try:
        report["stage"] = "robots"
        rules = oc.fetch(f"https://{YELLO_HOST}/robots.txt",YELLO_HOST,deadline)
        if not re.search(r"(?im)^\s*user-agent\s*:",rules):
            raise RuntimeError("robots unavailable")
        robot = RobotFileParser()
        robot.parse(rules.splitlines())
        delay = max(2,robot.crawl_delay(oc.UA) or robot.crawl_delay("*") or 0)
        def read(url):
            if not oc.permitted(rules,url):
                raise RuntimeError("robots disallowed")
            if time.monotonic()+delay+2 >= deadline:
                raise TimeoutError("scan budget reached")
            time.sleep(delay)
            return oc.fetch(url,YELLO_HOST,deadline)
        report["stage"] = "index"
        markup = read(YELLO_INDEX)
        links = early_links(markup)
        report["candidates"] = len(links)
        report["stage"] = "details"
        for link,title in list(links.items())[:3]:
            detail = read(link)
            report["checked"] += 1
            for row in extract(detail):
                if not row.get("url") or not row.get("datePosted"):
                    continue
                job = normalise(row,link,"EY",{YELLO_HOST},now,"EY early-career preview")
                if job and job["link"] == link and job["title"].casefold() == title.casefold():
                    report["verified"] += 1
                    break
        report["status"] = "verified_preview" if report["verified"] else "no_verified_india_sample"
    except (OSError,RuntimeError,ValueError,TypeError,AttributeError,KeyError) as exc:
        report.update(oc.error_fields(exc))
        if report.get("http") in (401,403,429) or report.get("reason")=="robots disallowed":
            report["status"] = "restricted"
    return report


def main():
    now = dt.datetime.now(dt.timezone.utc)
    cfg = json.loads(Path("config/sources.json").read_text())
    state_path = Path("data/publishing-state.json")
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    progress = state.get("official_progress", {})
    try:
        oc.collect(now,cfg["official_employers"],progress)
    except RuntimeError as exc:
        print("Official live collector:",str(exc))
    # Scheduled recovery owns Yello after registration; avoid repeated probes
    # on each code push. The legacy read-only probe is retained for tests.
    early = ({"status":"scheduled_recovery_only","candidates":0,"verified":0}
             if any(b.get("id")=="ey_early_yello" and b.get("recovery_probe") for b in cfg.get("public_big4_employers",[]))
             else probe_early(now))
    print("EARLY_CAREER_RESULT",json.dumps(early),flush=True)
    ey_board=next((b for b in cfg["official_employers"] if b["id"]=="ey" and b.get("enabled",True)),None)
    ey_health=progress.get("ey",{}).get("health",{})
    if ey_board and ey_health.get("status") not in ("error","restricted"):
        ey_dates=probe_ey_dates(ey_board,now)
    else:
        ey_dates={"status":"skipped_after_collection_failure","cutoff_certified":False}
    print("EY_DATE_ORDER_PROBE",json.dumps(ey_dates,ensure_ascii=False),flush=True)
    lines = ["## Official employer live coverage (read-only)",
             "A seven-day collection audit. No historical index census or Telegram publishing.",
             "| Employer | Status | Seen | Checked | Verified | Pending |",
             "| --- | --- | ---: | ---: | ---: | ---: |"]
    for board in cfg["official_employers"]:
        firm = board["id"]
        r = progress.get(firm,{}).get("health",{})
        status = r.get("status","unknown") if board.get("enabled", True) else "paused"
        if status == "paused":
            r = {}
        lines.append(f"| {firm} | {status} | {r.get('candidates',0)} | {r.get('checked',0)} | {r.get('matches',0)} | {r.get('pending',0)} |")
        if status not in ("ok","paused"):
            print(f"::warning title=Official employer coverage::{firm}: {status}; see per-employer diagnostics")
    lines.extend(["\n### Seven-day collection verification",
                 "| Employer | Recent dated index IDs | Current candidates | Classified | Verified | Window certified |",
                 "| --- | ---: | ---: | ---: | ---: | --- |"])
    for board in cfg["official_employers"]:
        if not board.get("enabled",True):
            continue
        r=progress.get(board["id"],{}).get("health",{})
        lines.append(f"| {board['id']} | {r.get('window_index_dated',0)} | {r.get('recent_current_candidates',0)} | {r.get('recent_current_classified',0)} | {r.get('recent_current_verified',0)} | {r.get('window_verified',False)} |")
        print("RECENT_WINDOW",json.dumps({"employer":board["id"],**r},ensure_ascii=False),flush=True)
    ey_early=ey_health.get("early_career_search")
    if ey_early:
        lines.append(f"EY SAP early-career keyword: {ey_early.get('keyword')} — {ey_early.get('candidates',0)} candidates, {ey_early.get('verified',0)} verified; coverage partial.")
    lines.append(f"EY sampled detail dates descending: {ey_dates.get('order_descending')}; original-date cutoff certified: **no**.")
    lines.append("Only current seven-day candidates are evaluated; date-less index rows require original detail dates. Index or sample coverage is not proof of 95% eligible-job recall.")
    lines.append(f"\nEY Yello early careers: **{early['status']}** — preview only, {early['candidates']} global candidates and {early['verified']} verified India samples.")
    if early["status"] != "verified_preview":
        print("::warning title=EY early career coverage::No verified India sample; not approved for publishing.")
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary,"a",encoding="utf-8") as output:
            output.write("\n".join(lines)+"\n")
    print("\n".join(lines))
    # Partial collection is reported visibly without making a third-party
    # restriction look like a failing unit test. Exit nonzero for total failures.
    if not any(progress.get(b["id"],{}).get("health",{}).get("status") in ("ok","partial","no_candidates")
               for b in cfg["official_employers"] if b.get("enabled",True)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
