"""Read-only targeted diagnostics, no publication and no retries on denial."""
import datetime as dt
import json,re,time
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.error import HTTPError
from scripts.official_careers import fetch, permitted, valid_detail
from scripts.professional_firms_preview import extract
from scripts.structured_jobs import microdata_fields
from scripts.delivery_rules import IST
from scripts.external_careers import Reader

class Markers(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags=set()
    def handle_starttag(self,tag,attrs):
        d=dict(attrs)
        if any(k in d for k in ("itemprop","itemtype")) or any(re.search(r"job|description|date|title|apply",str(d.get(k,"")),re.I) for k in ("class","id")):
            self.tags.add((tag,tuple((k,str(d[k])[:160]) for k in ("id","class","itemprop","itemtype") if k in d)))
def main():
    host="southasiacareers.deloitte.com"
    base="https://"+host
    deadline=time.monotonic()+35
    try:
        rules=fetch(base+"/robots.txt",host,deadline)
        idx=base+"/go/Deloitte-India-CA-Jobs/735144/"
        if not permitted(rules,idx):
            raise PermissionError("index disallowed")
        html=fetch(idx,host,deadline)
        candidates=extract(html,idx,"Deloitte",dt.datetime.now(IST).date(),qualification_first=True)
        print("DELOITTE_CANDIDATES",len(candidates))
        for candidate in candidates[:2]:
            if not permitted(rules,candidate["url"]):
                continue
            time.sleep(2)
            page=fetch(candidate["url"],host,deadline)
            fields,scope=microdata_fields(page)
            print("DELOITTE_PAGE",json.dumps(candidate),len(page),"scope",scope,"fields",json.dumps({k:[x[:200] for x in v] for k,v in fields.items() if k!="description"}),"desc lengths",[len(x) for x in fields.get("description",[])])
            job=valid_detail(candidate,page,"deloitte",dt.datetime.now(dt.timezone.utc))
            print("DELOITTE_VALIDATED",json.dumps({k:job[k] for k in ("title","geo","date","qualifications","ca_required","link")},ensure_ascii=False) if job else "not accepted")
            p=Markers();p.feed(page)
            print("DELOITTE_MARKERS",json.dumps(sorted(p.tags))[:10000])
    except Exception as e:
        print("DELOITTE_DIAGNOSTIC_ERROR",type(e).__name__,getattr(e,"code",""))
    # Determine whether Oracle's 404 occurs before any endpoint request.
    try:
        reader=Reader("kpmg_kgs")
        print("KPMG_ROBOTS_OK")
    except HTTPError as e:
        print("KPMG_ROBOTS_HTTP",e.code)
    except Exception as e:
        print("KPMG_ROBOTS_ERROR",type(e).__name__,str(e)[:100])
if __name__=="__main__":
    main()
