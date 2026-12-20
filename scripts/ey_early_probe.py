"""Fast live EY early-career smoke test; no state writes or delivery."""
import datetime as dt
import json
import re
import time
from pathlib import Path
from urllib.robotparser import RobotFileParser
from scripts import official_careers as oc
from scripts.recent_official import early_indexes, EARLY_TITLE, observed_page, detail_evidence
from scripts.delivery_rules import IST

def main():
    cfg=json.loads(Path("config/sources.json").read_text())
    board=next(b for b in cfg["official_employers"] if b["id"]=="ey")
    now=dt.datetime.now(dt.timezone.utc)
    deadline=time.monotonic()+45
    host=oc.OFFICIAL["ey"][1]
    report={"status":"unverified","matches":0,"candidates":0,"checked":0,"window_verified":False}
    try:
        rules=oc.fetch("https://"+host+"/robots.txt",host,deadline)
        if not re.search(r"(?im)^\s*user-agent\s*:",rules):
            raise RuntimeError("robots unavailable")
        rp=RobotFileParser();rp.parse(rules.splitlines())
        delay=max(1.5,rp.crawl_delay(oc.UA) or rp.crawl_delay("*") or 0)
        def read(url):
            if not oc.permitted(rules,url):
                raise RuntimeError("robots disallowed")
            if time.monotonic()+delay+2>=deadline:
                raise TimeoutError("scan budget reached")
            time.sleep(delay)
            return oc.fetch(url,host,deadline)
        term,index=early_indexes(board)[0]
        report["keyword"]=term
        markup=read(index)
        rows,counts,valid=observed_page(markup,index,"ey",0)
        candidates=[r for r in oc.index_rows(markup,index,"EY",now.astimezone(IST).date(),qualification_first=True,national_scope=True) if EARLY_TITLE.search(r["title"])]
        report.update(index_valid=valid,advertised_pages=counts[4] if counts else None,candidates=len(candidates))
        for row in candidates[:8]:
            job,status,date=detail_evidence(row,read(row["url"]),"ey",now)
            report["checked"]+=1
            report.setdefault("outcomes",[]).append({"id":oc.detail_id(row["url"],"ey"),"status":status,"date":date})
            if job:
                report["matches"]+=1
                report.setdefault("samples",[]).append({k:job[k] for k in ("title","date","geo","qualifications","link")})
        report["status"]="verified_sample" if report["matches"] else "no_verified_sample"
    except (OSError,RuntimeError,ValueError,TypeError,KeyError) as exc:
        report.update(oc.error_fields(exc))
    print("EY_EARLY_SMOKE",json.dumps(report,ensure_ascii=False),flush=True)

if __name__=="__main__":
    main()
