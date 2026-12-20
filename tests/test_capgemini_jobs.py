import datetime as dt
import unittest
from unittest.mock import patch
from scripts import capgemini_jobs as cap
from scripts.publish_jobs import configured_sources
from scripts.quality_control import review
from scripts.source_verification import verified_job

NOW=dt.datetime(2026,12,20,5,tzinfo=dt.timezone.utc)
CFG={"capgemini_india":{"company":"Capgemini","enabled":True,"approved_for_publishing":True,"official_careers_evidence":cap.reader.CAREERS_EVIDENCE},
     "sources":[{"id":"capgemini_india","enabled":True,"publish":True,"interval_hours":2}]}
JOB={"key":"official:capgemini_india:123","source_board":"capgemini_india","source_job_id":"123","company":"Capgemini","title":"Tax Analyst","geo":"Gurgaon, IN","date":"2026-12-19","posted_at":"2026-12-19","link":"https://careers.capgemini.com/job/Gurgaon-Tax-Analyst/123/","qualifications":["CA"]}
REPORT={"status":"verified_sample","jobs":[JOB],"sitemap_candidates":202,"checked":12,"sitemap_next_offset":12}
class CapgeminiProductionTests(unittest.TestCase):
    def test_publication_and_rotation(self):
        state={}
        with patch.object(cap.reader,"run",return_value=REPORT) as read:
            name,getter=configured_sources("publish",CFG,state,NOW)[0]
            jobs=getter(NOW)
            self.assertEqual(name,"capgemini_india")
            self.assertEqual(read.call_args.kwargs["sitemap_offset"],0)
            self.assertTrue(read.call_args.kwargs["sitemap_only"])
            self.assertNotIn("control",read.call_args.kwargs)
            self.assertEqual(state["adapter_health"][name][name]["cursor"],12)
            getter(NOW+dt.timedelta(hours=2))
            self.assertEqual(read.call_args.kwargs["sitemap_offset"],12)
        passed,counts=review(jobs,CFG,state,NOW)
        self.assertIn(JOB["key"],passed)
        self.assertEqual(counts["tier_A"],1)
        self.assertFalse(verified_job(dict(jobs[0],source_job_id="999"),CFG,NOW))
        self.assertFalse(verified_job(dict(jobs[0],posted_at="2026-11-19"),CFG,NOW))
        self.assertFalse(verified_job(jobs[0],{},NOW))
    def test_cooldown_and_no_stale_reuse(self):
        health={}
        with patch.object(cap.reader,"run",return_value={"status":"policy_or_http_failure","http":429,"jobs":[]}) as read:
            self.assertEqual(cap.collect(NOW,{},health),[])
            read.assert_not_called()
            self.assertEqual(cap.collect(NOW,CFG,health),[])
            self.assertEqual(cap.collect(NOW+dt.timedelta(hours=2),CFG,health),[])
            read.assert_called_once()
            self.assertEqual(health[cap.BOARD]["status"],"cooldown")
        with patch.object(cap.reader,"run",return_value=dict(REPORT,jobs=[])):
            self.assertEqual(cap.collect(NOW,CFG,{}),[])
