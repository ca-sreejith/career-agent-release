import datetime as dt
import unittest
from unittest.mock import patch
from scripts import quality_control as qc, system_health as sh
from scripts.delivery_rules import fresh,delivery_done,reservation,experience_text
from scripts.official_careers import valid_detail
from test_recent_official import detail,D,make_page,NOW,EY
import test_recent_official as fixtures

CFG={"official_employers":[{"id":"ey","approved_for_publishing":True}]}
def official(n):
    url=f"https://careers.ey.com/ey/job/Analyst/{n}/"
    return valid_detail({"url":url,"title":"Analyst","location":"Kochi, IN"},detail(url=url),"ey",NOW)

class QualityTests(unittest.TestCase):
    def test_identical_title_different_ids(self):
        a,b=official(1),official(2)
        self.assertNotEqual(a["key"],b["key"])
        self.assertEqual(a["legacy_key"],b["legacy_key"])
        result,c=qc.review([a,b],CFG,{},NOW)
        self.assertEqual(len(result),2)
        self.assertEqual(c["passed"],2)
    def test_url_alias_and_historical_reservation(self):
        a=official(1)
        b=dict(a,key="other",link=a["link"]+"?utm_source=test")
        result,c=qc.review([a,dict(a,key="other")],CFG,{},NOW)
        self.assertEqual(c["duplicates"],1)
        self.assertTrue(delivery_done(b,{a["key"]:reservation(a,NOW)}))
    def test_quarantine_reobserved(self):
        a=official(1)
        state={}
        self.assertFalse(qc.review([dict(a,qualifications=[])],CFG,state,NOW)[0])
        self.assertEqual(len(state["quality_quarantine"]),1)
        self.assertTrue(qc.review([a],CFG,state,NOW)[0])
        self.assertFalse(state["quality_quarantine"])
    def test_aggregator_and_bad_expiry(self):
        a=official(1)
        self.assertFalse(qc.review([dict(a,source="LinkedIn")],CFG,{},NOW)[0])
        self.assertFalse(fresh(dict(a,expires_at="invalid"),NOW))
    def test_experience_evidence(self):
        self.assertEqual(experience_text("Minimum 3 years of relevant experience."),"Minimum 3 years of relevant experience")
        self.assertEqual(experience_text("We have 30 years in business"),"See employer listing")
    def test_private_health_format(self):
        msg=sh.format_report({"status":"finished","published":2,"official":{"ey":{"status":"partial","pending":3}}})
        self.assertIn("Published: 2",msg)
        self.assertIn("seven-day coverage certified: False",msg)
    def test_public_and_private_queue_counts_are_separate(self):
        a,b,c=official(1),official(2),official(3)
        state={"vacancy_queue":{j["key"]:j for j in (a,b,c)},
               "jobs":{a["key"]:reservation(a,NOW),b["key"]:reservation(b,NOW)},
               "private_ca_jobs":{b["key"]:reservation(b,NOW)}}
        with patch.object(sh,"checkpoint"):
            r={}
            sh.snapshot(r,state,NOW)
        self.assertEqual(r["queued"],3)
        self.assertEqual(r["queue_public_pending"],1)
        self.assertEqual(r["queue_private_only"],1)
    def test_targeted_scan_never_claims_census(self):
        mem={"recent_v1":True,"identity_v2":True,"last_census":NOW.isoformat(),"ids":{str(i):{"seen":"2026-12-19","first":NOW.isoformat(),"index":0,"page":0} for i in range(1,51)}}
        pages={0:make_page("deloitte",0,25,["Dec 18, 2026"]*25)}
        _,r,_,calls=fixtures.RecentWindowTests().run_scan(dict(D,targeted_recheck=True),pages,lambda row,*a:({"key":row["url"]},"verified","2026-12-18"),mem)
        self.assertEqual(r["scan_mode"],"targeted_recent_recheck")
        self.assertFalse(r["window_verified"])
        self.assertEqual(r["checked"],25)
    def test_ey_unknown_does_not_hold_frontier(self):
        pages={n:make_page("ey",n,100,[None]*25) for n in range(3)}
        _,r,mem,_=fixtures.RecentWindowTests().run_scan(EY,pages,lambda *a:(None,"unresolved",None))
        self.assertEqual(mem["recent_cursor"],3)
        self.assertEqual(r["pending"],75)

if __name__=="__main__":
    unittest.main()
