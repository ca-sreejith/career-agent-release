import datetime as dt
import json
import unittest
from scripts.pwc_crosscheck import workday_detail,verify_pair,india_requisition
from scripts.browser_collection import recovery_plan,valid,SOURCE

NOW=dt.datetime(2026,12,20,10,tzinfo=dt.timezone.utc)
INDIA="https://www.pwc.in/in/en/careers/experienced-jobs/description.html?wdjobreqid=123456WD&wdcountry=IND&wdjobsite=Global_Experienced_Careers"
WORKDAY="https://pwc.wd3.myworkdayjobs.com/Global_Experienced_Careers/job/Kochi/Tax-Associate_123456WD"
TITLE="Tax Associate"
INDIA_TEXT=TITLE+"\nApply Now"
WORKDAY_TEXT=TITLE+"\njob requisition id\n123456WD\nApply\nPosted on\nPosted 2 Days Ago"

def markup(**changes):
    row={"@type":"JobPosting","title":TITLE,"identifier":{"value":"123456WD"},
         "datePosted":"2026-12-18","url":WORKDAY,
         "hiringOrganization":{"name":"PwC"},"jobLocation":{"address":{"addressCountry":"IN","addressLocality":"Kochi"}},
         "description":"Qualifications: Chartered Accountant required"}
    row.update(changes)
    return '<script type="application/ld+json">'+json.dumps(row)+'</script>'

def pair(**changes):
    args=dict(india_link=INDIA,index_title=TITLE,india_markup="",india_text=INDIA_TEXT,apply_hrefs=[WORKDAY+"/apply"],
        workday_url=WORKDAY,workday_markup=markup(),workday_text=WORKDAY_TEXT,workday_apply=True,now=NOW)
    args.update(changes)
    return verify_pair(**args)

class PwcCrosscheckTests(unittest.TestCase):
    def test_valid_exact_link_and_date(self):
        self.assertEqual(workday_detail(INDIA,[WORKDAY+"/apply"]),WORKDAY)
        status,job=pair()
        self.assertEqual(status,"verified")
        self.assertEqual(job["source_job_id"],"123456WD")
        self.assertEqual(job["date"],"2026-12-18")
        self.assertEqual(job["link"],INDIA)
        self.assertEqual(job["verified_workday_url"],WORKDAY)
        self.assertTrue(job["ca_required"])

    def test_invalid_apply_targets(self):
        for href in (WORKDAY,WORKDAY+"/apply?foo=1",WORKDAY.replace("123456WD","123456WD-1")+"/apply",
                     WORKDAY.replace("123456WD","123457WD")+"/apply",
                     WORKDAY.replace("pwc.wd3.myworkdayjobs.com","evil.example")+"/apply",
                     WORKDAY.replace("Global_Experienced_Careers","Other")+"/apply"):
            self.assertFalse(workday_detail(INDIA,[href]),href)
        self.assertFalse(workday_detail(INDIA.replace("IND&","GBR&"),[WORKDAY+"/apply"]))
        self.assertFalse(workday_detail(INDIA,[WORKDAY+"/apply",WORKDAY.replace("/Kochi/","/Mumbai/")+"/apply"]))
    
    def test_relative_and_stale_dates_withheld(self):
        for date in ("","Posted 2 Days Ago","2026-12-01","2026-12-21"):
            self.assertIsNone(pair(workday_markup=markup(datePosted=date))[1])
        self.assertIsNone(pair(workday_text=WORKDAY_TEXT.replace("Posted 2 Days Ago","December 17, 2026"))[1])
        self.assertIsNone(pair(india_text=INDIA_TEXT+"\nPosted on\nDecember 17, 2026")[1])

    def test_mismatched_or_incomplete_evidence(self):
        for changes in (
            {"workday_text":WORKDAY_TEXT.replace("123456WD","999999WD")},
            {"workday_markup":markup(identifier={"value":"999999WD"})},
            {"workday_text":WORKDAY_TEXT.replace(TITLE,"Other job")},
            {"workday_markup":markup(hiringOrganization={"name":"Fake PwC Agency"})},
            {"workday_markup":markup(jobLocation={"address":{"addressCountry":"US","addressLocality":"New York"}})},
            {"workday_markup":markup(description="Engineering experience required")},
            {"workday_apply":False},
            {"workday_text":WORKDAY_TEXT+"\nThis job is no longer available"},
            {"workday_markup":markup(active=False)},
            {"workday_markup":markup(validThrough="2026-12-20")},
            {"workday_text":WORKDAY_TEXT+"\nEnd Date\nTomorrow"},
            {"india_text":"Different title\nApply Now"},
        ):
            with self.subTest(changes=changes):
                self.assertIsNone(pair(**changes)[1])

    def test_visible_exact_date_fallback(self):
        text=TITLE+"\nJob Requisition ID\n123456WD\nPosting Date\nDecember 18, 2026\nLocation\nKochi, India\nQualifications\nChartered Accountant required\nApply"
        status,job=pair(workday_markup="",workday_text=text)
        self.assertEqual(status,"verified")
        self.assertEqual(job["date"],"2026-12-18")

    def test_old_workday_cooldown_survives_paired_route(self):
        board={"id":"pwc_india_public","enabled":False,"approved_for_publishing":False,"recovery_probe":True,
               "crosscheck_workday":True,"official_careers_evidence":"https://www.pwc.in/careers/job-search.html"}
        sibling={"id":"pwc_workday_public","enabled":False,"approved_for_publishing":False,"recovery_probe":False,
                 "recovery_not_before":(NOW+dt.timedelta(hours=1)).isoformat()}
        cfg={"public_big4_employers":[board,sibling]}
        self.assertIsNone(recovery_plan(cfg,{},NOW)[0])
        prior={"pwc_workday_public":{"last_attempt":NOW.isoformat()}}
        self.assertIsNone(recovery_plan(cfg,prior,NOW+dt.timedelta(hours=2))[0])
        self.assertEqual(recovery_plan(cfg,prior,NOW+dt.timedelta(hours=24))[0],"pwc_india_public")

    def test_paired_proof_gate_when_approved_later(self):
        _,job=pair()
        cfg={"public_big4_employers":[{"id":"pwc_india_public","enabled":True,"approved_for_publishing":True,
               "crosscheck_workday":True,"official_careers_evidence":"https://www.pwc.in/careers/job-search.html"}]}
        job["source"]=SOURCE
        self.assertTrue(valid(job,cfg))
        self.assertFalse(valid(dict(job,verified_workday_url=WORKDAY.replace("123456WD","999999WD")),cfg))
        self.assertFalse(valid(dict(job,date_evidence="discovery_date"),cfg))
        cfg["public_big4_employers"][0]["approved_for_publishing"]=False
        self.assertFalse(valid(job,cfg))

    def test_apply_regex_uses_playwright_compatible_flags(self):
        from scripts.pwc_crosscheck import APPLY
        self.assertNotIn("(?i)",APPLY.pattern)
        self.assertTrue(APPLY.fullmatch("Apply Now"))
        self.assertFalse(APPLY.fullmatch("Apply to other jobs"))

    def test_pair_has_priority_only_when_due(self):
        base={"enabled":False,"approved_for_publishing":False,"recovery_probe":True,
              "official_careers_evidence":"https://www.pwc.in/careers/job-search.html"}
        cfg={"public_big4_employers":[dict(base,id="ey_early_yello"),dict(base,id="pwc_india_public",crosscheck_workday=True)]}
        self.assertEqual(recovery_plan(cfg,{},NOW)[0],"pwc_india_public")
        prior={"pwc_india_public":{"last_attempt":NOW.isoformat()}}
        self.assertEqual(recovery_plan(cfg,prior,NOW+dt.timedelta(hours=2))[0],"ey_early_yello")
