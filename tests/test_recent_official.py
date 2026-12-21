import datetime as dt
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from scripts import recent_official as recent, official_careers as oc

NOW=dt.datetime(2026,12,19,8,tzinfo=dt.timezone.utc)
D={"id":"deloitte","index":"https://southasiacareers.deloitte.com/go/Deloitte-India/718244/?q=&sortColumn=referencedate&sortDirection=desc","recent_window":True,"detail_limit":100}
EY={"id":"ey","index":"https://careers.ey.com/ey/search/?locationsearch=India","recent_window":True,"detail_limit":100}
RULES="User-agent: *\nAllow: /"

def make_page(firm,number,total,dates,loc="Kochi, IN"):
    start=number*25+1
    end=start+len(dates)-1
    pages=(total+24)//25
    prefix="/ey/job/" if firm=="ey" else "/job/"
    rows="".join(f'<tr><td><a href="{prefix}Analyst/{i}/">Analyst</a></td><td>{loc}</td>'
                 +(f'<td>{date}</td>' if date else "")+"</tr>" for i,date in enumerate(dates,start))
    return f'<p>Results {start} – {end} of {total} Page {number+1} of {pages}</p><table>{rows}</table>'

def detail(title="Analyst",date="2026-12-18",company="EY",url="https://careers.ey.com/ey/job/Analyst/1/",description="Chartered Accountant required for financial reporting."):
    data={"@type":"JobPosting","title":title,"datePosted":date,"url":url,
          "hiringOrganization":{"name":company},"jobLocation":{"address":{"addressCountry":"IN","addressLocality":"Kochi"}},"description":description}
    return '<script type="application/ld+json">'+json.dumps(data)+'</script>'

def report():
    return dict(pages=0,checked=0,errors=0,rejected=0)

class RecentWindowTests(unittest.TestCase):
    def run_scan(self,board,pages,assessment,mem=None,now=NOW,queued_keys=()):
        calls=[]
        mem={} if mem is None else mem
        r=report()
        def read(url,*,index=False):
            calls.append((url,index))
            if index:
                for number,html in pages.items():
                    if url==oc.page_url(board["index"],board["id"],number):
                        return html,url
                raise AssertionError("unexpected index page")
            return "detail",url
        with patch.object(recent,"detail_evidence",side_effect=assessment):
            jobs=recent.scan_recent(board,now,mem,r,read,queued_keys)
        return jobs,r,mem,calls

    def test_deloitte_stops_at_confirmed_dated_boundary(self):
        pages={0:make_page("deloitte",0,75,["Dec 18, 2026"]*25),
               1:make_page("deloitte",1,75,["Dec 10, 2026"]*25)}
        jobs,r,_,calls=self.run_scan(D,pages,lambda row,*args:({"key":row["url"]},"verified","2026-12-18"))
        self.assertEqual(len(jobs),25)
        self.assertEqual(r["window_index_dated"],25)
        self.assertEqual(r["pages"],2)
        self.assertTrue(r["window_verified"])
        self.assertFalse(any("/50/" in u for u,index in calls if index))

    def test_out_of_order_does_not_stop(self):
        pages={0:make_page("deloitte",0,75,["Dec 10, 2026","Dec 18, 2026"]+["Dec 10, 2026"]*23),
               1:make_page("deloitte",1,75,["Dec 10, 2026"]*25),
               2:make_page("deloitte",2,75,["Dec 19, 2026"]*25)}
        _,r,_,_=self.run_scan(D,pages,lambda row,*args:({"key":row["url"]},"verified",row["date"]))
        self.assertEqual(r["pages"],3)
        self.assertEqual(r["window_index_dated"],26)
        self.assertFalse(r["window_verified"])

    def test_unknown_date_not_published_or_certified_deloitte(self):
        pages={0:make_page("deloitte",0,2,["Dec 19, 2026",None])}
        jobs,r,_,_=self.run_scan(D,pages,lambda row,*args:({"key":row["url"]},"verified",row["date"]))
        self.assertEqual(len(jobs),1)
        self.assertEqual(r["window_index_unknown_dates"],1)
        self.assertFalse(r["window_verified"])

    def test_ey_stale_details_not_retried_or_queued(self):
        pages={n:make_page("ey",n,75,[None]*25) for n in range(3)}
        jobs,r,mem,_=self.run_scan(EY,pages,lambda *args:(None,"outside_window","2026-12-01"))
        self.assertFalse(jobs)
        self.assertEqual(r["outside_window"],75)
        self.assertEqual(r["pending"],0)
        self.assertFalse(r["window_verified"])
        self.assertEqual(mem["recent_cursor"],1)
        jobs,r,_,calls=self.run_scan(EY,pages,lambda *args:self.fail("old vacancy checked again"),mem,NOW+dt.timedelta(hours=2))
        self.assertFalse(jobs)
        self.assertFalse(any(not idx for _,idx in calls))

    def test_missing_detail_metadata_stays_unresolved(self):
        pages={n:make_page("ey",n,75,[None]*25) for n in range(3)}
        jobs,r,mem,_=self.run_scan(EY,pages,lambda *args:(None,"unresolved",None))
        self.assertFalse(jobs)
        self.assertEqual(r["pending"],75)
        self.assertEqual(r["recent_current_classified"],0)
        self.assertFalse(r["window_verified"])
        self.assertNotIn("checked",mem["ids"]["1"])

    def test_original_dates_and_verified_detail(self):
        row={"url":"https://careers.ey.com/ey/job/Analyst/1/","title":"Analyst","date":None,"location":"Kochi, IN"}
        job,status,date=recent.detail_evidence(row,detail(),"ey",NOW)
        self.assertTrue(job)
        self.assertEqual((status,date),("verified","2026-12-18"))
        job,status,date=recent.detail_evidence(row,detail(date="2026-12-01"),"ey",NOW)
        self.assertIsNone(job)
        self.assertEqual(status,"outside_window")
        self.assertEqual(recent.detail_evidence(row,detail(date=""),"ey",NOW),(None,"unresolved",None))
        self.assertEqual(recent.detail_evidence(row,detail(title="Other"),"ey",NOW),(None,"unresolved",None))

    def test_mismatched_visible_index_date_withheld(self):
        url="https://southasiacareers.deloitte.com/job/Analyst/1/"
        row={"url":url,"title":"Analyst","date":"2026-12-19","location":"Kochi, IN"}
        job,status,_=recent.detail_evidence(row,detail(company="Deloitte",url=url),"deloitte",NOW)
        self.assertIsNone(job)
        self.assertEqual(status,"unresolved")
        job,status,_=recent.detail_evidence(row,detail(date="2026-12-01",company="Deloitte",url=url),"deloitte",NOW)
        self.assertIsNone(job)
        self.assertEqual(status,"outside_window")

    def test_partial_schema_not_counted_as_ineligible(self):
        row={"url":"https://careers.ey.com/ey/job/Analyst/1/","title":"Analyst","date":None}
        job,status,date=recent.detail_evidence(row,detail(description=""),"ey",NOW)
        self.assertEqual((job,status,date),(None,"unresolved","2026-12-18"))

    def test_queue_rechecks_prior_pages_and_preserves_new_discovery(self):
        board=dict(EY,queue_recheck_pages=4,detail_limit=70)
        pages={n:make_page("ey",n,200,[None]*25) for n in (0,1,2,4,5)}
        ids={str(i):{"seen":"2026-12-19","date":"2026-12-18","result":"verified",
                     "first":NOW.isoformat(),"checked":NOW.isoformat(),
                     "index":0,"page":(i-1)//25,"delivery_key":f"official:ey:{i}"}
             for i in range(101,151)}
        memory={"recent_v1":True,"identity_v2":True,"ids":ids}
        queued={v["delivery_key"] for v in ids.values()}
        def assess(row,*args):
            return {"key":"official:ey:"+oc.detail_id(row["url"],"ey")},"verified","2026-12-18"
        jobs,r,_,calls=self.run_scan(board,pages,assess,memory,queued_keys=queued)
        self.assertEqual(r["queue_pages_checked"],2)
        self.assertGreater(r["queued_reverified"],12)
        self.assertTrue(any(job["key"] not in queued for job in jobs))
        self.assertTrue(any("startrow=100" in url for url,index in calls if index))
        self.assertFalse(r["window_verified"])

    def test_queue_page_rotation_does_not_starve_sparse_pages(self):
        history={str(i):{"index":0,"page":1 if i<20 else 2,"delivery_key":str(i)}
                 for i in range(21)}
        memory={}
        queued=set(history)
        self.assertEqual(recent.queue_page_targets(history,queued,memory,{0:"index"},1),[(0,1)])
        memory["queue_page_attempts"]["0:1"]=NOW.isoformat()
        self.assertEqual(recent.queue_page_targets(history,queued,memory,{0:"index"},1),[(0,2)])

    def test_queue_order_reserves_new_intake_and_existing_cap(self):
        pending=[f"new-{i}" for i in range(30)]
        queued=[f"queued-{i}" for i in range(100)]
        order=recent.drain_order(pending,queued,[],40,True)[:40]
        self.assertEqual(sum(x.startswith("queued-") for x in order),30)
        self.assertEqual(sum(x.startswith("new-") for x in order),10)

    def test_absent_queued_record_never_delivered(self):
        board=dict(EY,queue_recheck_pages=4)
        pages={n:make_page("ey",n,75,[None]*25) for n in range(3)}
        memory={"recent_v1":True,"identity_v2":True,"ids":{"999":{"seen":"2026-12-19",
                "date":"2026-12-18","index":0,"page":0,"result":"verified","delivery_key":"official:ey:999",
                "checked":NOW.isoformat()}}}
        def assess(row,*args):
            self.assertNotIn("/999/",row["url"])
            return {"key":"official:ey:"+oc.detail_id(row["url"],"ey")},"verified","2026-12-18"
        jobs,r,_,_=self.run_scan(board,pages,assess,memory,queued_keys={"official:ey:999"})
        self.assertNotIn("official:ey:999",{j["key"] for j in jobs})
        self.assertEqual(r["queued_reverified"],0)

    def test_robots_transport_retry_and_denial_not_retried(self):
        board=dict(EY,queue_recheck_pages=4)
        with patch.object(oc,"fetch",side_effect=[URLError("transient"),RULES]) as fetch, \
             patch.object(oc.time,"sleep"), patch.object(recent,"scan_recent",return_value=[]):
            r=report()
            oc.scan(board,NOW,{},r)
            self.assertTrue(r["robots_transport_retry"])
            self.assertEqual(fetch.call_count,2)
        with patch.object(oc,"fetch",side_effect=HTTPError(board["index"],403,"Denied",{},None)) as fetch:
            with self.assertRaises(HTTPError):
                oc.scan(board,NOW,{},report())
            self.assertEqual(fetch.call_count,1)

if __name__=="__main__":
    unittest.main()

class EarlyCareerTargetTests(unittest.TestCase):
    def test_targeted_nationwide_query_reuses_gate_and_identity(self):
        board=dict(EY,early_career_keywords=["intern","articleship"])
        term,index=recent.early_indexes(board)[0]
        self.assertEqual(term,"intern")
        self.assertIn("locationsearch=India",index)
        self.assertIn("q=intern",index)
        mem={}
        r=report()
        calls=[]
        def read(url,*,index=False):
            if index:
                if "q=intern" in url:
                    return make_page("ey",0,1,[None]).replace("/Analyst/1/","/Summer-intern/999/").replace(">Analyst<",">Summer intern<"),url
                return make_page("ey",0,1,[None]),url
            calls.append(url)
            return "detail",url
        def assess(row,*args):
            return {"key":"official:ey:"+oc.detail_id(row["url"],"ey")},"verified","2026-12-18"
        with patch.object(recent,"detail_evidence",side_effect=assess):
            jobs=recent.scan_recent(board,NOW,mem,r,read)
        self.assertEqual({j["key"] for j in jobs},{"official:ey:1","official:ey:999"})
        self.assertEqual(r["early_career_search"]["verified"],1)
        self.assertEqual(r["early_career_search"]["keyword"],"intern")
        self.assertEqual(mem["early_career_rotation"],1)
        self.assertFalse(r["window_verified"])
