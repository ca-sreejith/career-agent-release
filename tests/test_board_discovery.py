import datetime as dt
import unittest
from scripts.board_discovery import lead, annotate, matched, cooldown_until, search_plan, merge_leads, collect_boards, recovery_sites, prior_cooldowns

NOW=dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
def row(**kw):
    r={"site":"linkedin","job_url":"https://www.linkedin.com/jobs/view/123/",
       "job_url_direct":"https://jobs.lever.co/Sprinto/abc","title":"Finance Analyst",
       "company":"Sprinto","location":"Kochi, India","date_posted":"2026-12-14"}
    r.update(kw)
    return r
def employer(**kw):
    j={"key":"1","title":"Finance Analyst","company":"Sprinto","geo":"Kochi, India",
       "link":"https://jobs.lever.co/Sprinto/abc","date":"2026-12-14"}
    j.update(kw)
    return j
class BoardDiscoveryTests(unittest.TestCase):
    def test_three_boards(self):
        for site,url in [("linkedin",row()["job_url"]),("indeed","https://in.indeed.com/viewjob?jk=abc"),("naukri","https://www.naukri.com/job-listings-abc-123")]:
            self.assertEqual(lead(row(site=site,job_url=url),NOW)["site"],site)
    def test_rejections(self):
        for r in [row(site=""),row(site="other"),row(job_url="https://linkedin.com.fake.example/jobs/view/123"),row(date_posted=None),row(date_posted="2026-12-01"),row(location="London, UK")]:
            self.assertIsNone(lead(r,NOW),r)
    def test_confirmed_link(self):
        j=employer()
        self.assertTrue(matched(lead(row(),NOW),j,NOW))
        self.assertEqual(annotate([j],[lead(row(),NOW)],NOW)[0]["discovered_on"],["linkedin"])
    def test_unmatched_not_published(self):
        self.assertEqual(annotate([], [lead(row(),NOW)],NOW),[])
        j=employer(company="Different Employer")
        self.assertNotIn("discovered_on",annotate([j],[lead(row(),NOW)],NOW)[0])
    def test_exact_metadata_fallback(self):
        item=lead(row(job_url_direct=None),NOW)
        self.assertTrue(matched(item,employer(),NOW))
        self.assertFalse(matched(item,employer(geo="Mumbai, India"),NOW))
        self.assertFalse(matched(item,employer(date="2026-12-13"),NOW))

    def test_access_cooldown(self):
        self.assertEqual(cooldown_until("HTTP 429",NOW),(NOW+dt.timedelta(days=1)).isoformat())
        self.assertEqual(cooldown_until("HTTP 403",NOW),(NOW+dt.timedelta(days=7)).isoformat())
        self.assertIsNone(cooldown_until("network timeout",NOW))

    def test_expanded_plan(self):
        plan=search_plan(NOW)
        self.assertEqual(len(plan),4)
        self.assertEqual(len({x[0] for x in plan}),4)
        self.assertTrue(any(x[1]=="India" for x in plan))
        self.assertTrue(any("Kerala" in x[1] for x in plan))
    def test_city_alias(self):
        item=lead(row(job_url_direct=None,location="Cochin, India"),NOW)
        self.assertTrue(matched(item,employer(),NOW))

    def test_cross_run_lead_history(self):
        state={}
        item=lead(row(),NOW)
        self.assertEqual(merge_leads(state,[item,item],NOW),[item])
        later=NOW+dt.timedelta(days=2)
        saved=merge_leads(state,[],later)
        self.assertEqual(saved,[item])
        self.assertEqual(annotate([employer()],saved,later)[0]["discovered_on"],["linkedin"])
        self.assertEqual(merge_leads(state,[],NOW+dt.timedelta(days=8)),[])


    def test_platform_failure_isolated(self):
        calls=[]
        class Result:
            def __init__(self,records,errors):
                self.records=records
                self.attrs={"errors":errors}
            def to_dict(self,orient):
                return self.records
        def scrape(**kwargs):
            site=kwargs["site_name"][0]
            calls.append(site)
            if site=="linkedin":
                raise RuntimeError("HTTP 429")
            if site=="indeed":
                return Result([],{"indeed":"HTTP 403"})
            return Result([row(site="naukri",job_url="https://www.naukri.com/job-listings-abc-123",date_posted="2026-12-30")],{})
        now=dt.datetime(2026,12,31,12,tzinfo=dt.timezone.utc)
        state={"board_recovered":{"linkedin":"2026-12-29T00:00:00Z","indeed":"2026-12-29T00:00:00Z"}}
        result=list(collect_boards(scrape,now,state,clock=lambda:0))[-1]
        self.assertEqual(calls.count("linkedin"),1)
        self.assertEqual(calls.count("indeed"),1)
        self.assertEqual(calls.count("naukri"),4)
        self.assertEqual(result["counts"]["naukri"],1)
        self.assertIn("HTTP 429",result["status"]["linkedin"])
        self.assertIn("HTTP 403",result["status"]["indeed"])

    def test_one_recovery_probe(self):
        now=dt.datetime(2026,12,31,12,tzinfo=dt.timezone.utc)
        state={"board_cooldowns":{"naukri":"2026-12-30T00:00:00Z"}}
        class Result:
            attrs={}
            def to_dict(self,orient):
                return []
        calls=[]
        def scrape(**kwargs):
            calls.append(kwargs)
            return Result()
        result=list(collect_boards(scrape,now,state,clock=lambda:0))[-1]
        self.assertEqual(len(calls),3)
        self.assertTrue(all(c["results_wanted"]==5 for c in calls))
        self.assertEqual(result["recovered"],[])
        self.assertEqual(recovery_sites(state,now),{"linkedin","indeed","naukri"})

    def test_active_cooldown_is_respected(self):
        now=dt.datetime(2026,12,31,12,tzinfo=dt.timezone.utc)
        state={"board_cooldowns":{s:"2027-01-01T00:00:00Z" for s in ("linkedin","indeed","naukri")}}
        def scrape(**kwargs):
            self.fail("A restricted source was called")
        result=list(collect_boards(scrape,now,state,clock=lambda:0))[-1]
        self.assertEqual(sum(result["attempts"].values()),0)
