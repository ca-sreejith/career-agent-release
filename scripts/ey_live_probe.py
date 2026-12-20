"""Read-only smoke test against a real official EY listing; no Telegram."""
import datetime as dt
import json
import re
import time
from urllib.robotparser import RobotFileParser
from scripts.official_careers import fetch, permitted, UA, valid_detail
from scripts.structured_jobs import extract, extract_microdata, microdata_fields, normalise

HOST="careers.ey.com"
URL="https://careers.ey.com/ey/job/Gurugram-Senior-Manager-Tech-Consulting-National-CNS-TC-Platforms-Gurgaon-HR-122003/1466223133/"
TITLE="Senior Manager - Tech Consulting - National - CNS - TC - Platforms - Gurgaon"

def main():
    now=dt.datetime.now(dt.timezone.utc)
    deadline=time.monotonic()+35
    try:
        rules=fetch("https://"+HOST+"/robots.txt",HOST,deadline)
        if not re.search(r"(?im)^\s*user-agent\s*:",rules) or not permitted(rules,URL):
            print("EY_LIVE_RESULT: robots unavailable or disallowed; no request to listing")
            return
        rp=RobotFileParser()
        rp.parse(rules.splitlines())
        delay=max(1.5,rp.crawl_delay(UA) or rp.crawl_delay("*") or 0)
        if delay+2>deadline-time.monotonic():
            print("EY_LIVE_RESULT: deferred due to crawl delay")
            return
        time.sleep(delay)
        page=fetch(URL,HOST,deadline)
        rows=extract(page)
        print("EY live page: bytes",len(page),"; structured JobPosting nodes",len(rows))
        fields,scope=microdata_fields(page)
        print('EY microdata metadata:',json.dumps({k:[str(v)[:150] for v in vals] for k,vals in fields.items() if k!='description'},ensure_ascii=False)[:1800],'; job scope:',scope,'; description lengths:',[len(x) for x in fields.get('description',[])])
        for row in rows or extract_microdata(page,URL,'EY'):
            print("EY structured metadata:",json.dumps({k:row.get(k) for k in ("title","datePosted","hiringOrganization","jobLocation")},ensure_ascii=False)[:1500])
        # Direct page test, not proof of current search-index membership.
        candidate={"url":URL,"title":TITLE,"date":None}
        job=valid_detail(candidate,page,"ey",now)
        if job:
            print("EY_LIVE_RESULT:",json.dumps({"title":job["title"],"date":job["date"],"geo":job["geo"],"qualifications":job["qualifications"],"ca_required":job["ca_required"]},ensure_ascii=False))
        else:
            print("EY_LIVE_RESULT: direct page fetched but detail validation did not pass")
            # Schema diagnostics only; no job-description text or personal information.
            print("EY field markers:", sorted(set(re.findall(r'itemprop\s*=\s*["\']([A-Za-z]+)["\']',page,re.I))))
    except (OSError,ValueError,RuntimeError) as exc:
        print("EY_LIVE_RESULT: access or retrieval error",type(exc).__name__,getattr(exc,"code",""))
if __name__=="__main__":
    main()
