import datetime as dt
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from scripts import crowe_jobs as c
from scripts.publish_jobs import configured_sources
from scripts.quality_control import review
from scripts.source_verification import verified_job
NOW=dt.datetime(2026,12,20,5,tzinfo=dt.timezone.utc)
CFG={"crowe_india":{"company":c.COMPANY,"enabled":True,"approved_for_publishing":True,"official_careers_evidence":c.reader.INDEX},
     "sources":[{"id":"crowe_india","enabled":True,"publish":True,"interval_hours":2}]}
JOB={"key":"official:crowe_india:R-123","source_board":"crowe_india","source_job_id":"R-123","company":c.COMPANY,
     "title":"Audit Analyst","geo":"Noida, India","date":"2026-12-18","posted_at":"2026-12-18","source_detail_date":"2026-12-19",
     "source_index_date":"2026-12-18","link":"https://careers.crowe.com/job/CROCROUSR123EXTERNALENUS/Audit-Analyst","qualifications":["CA"]}
REPORT={"jobs":[JOB],"recent_india_cards":35,"details_checked":16,"pages_checked":18,"next_cursor":16,"outcomes":{"verified":1}}
class CroweProductionTests(unittest.TestCase):
    def test_provenance_and_rotation(self):
        state={}
        with patch.object(c.reader,"run",return_value=REPORT) as read:
            name,getter=configured_sources("publish",CFG,state,NOW)[0]
            jobs=getter(NOW)
            self.assertEqual(name,"crowe_india")
            read.assert_called_once_with(NOW,pages=18,detail_limit=16,cursor=0)
            getter(NOW+dt.timedelta(hours=2))
            self.assertEqual(read.call_args.kwargs["cursor"],16)
        passed,counts=review(jobs,CFG,state,NOW)
        self.assertIn(JOB["key"],passed)
        self.assertEqual(counts["tier_A"],1)
        for changes in ({"posted_at":"2026-12-19"},{"source_job_id":"R-124"},{"company":"Other"},{"source_detail_date":None},{"link":"https://evil.example/job/R-123/Audit-Analyst"}):
            self.assertFalse(verified_job(dict(jobs[0],**changes),CFG,NOW))
        self.assertFalse(verified_job(jobs[0],{},NOW))
    def test_approval_restriction_and_live_only(self):
        health={}
        with patch.object(c.reader,"run",side_effect=HTTPError(c.reader.INDEX,429,"limited",None,None)) as read:
            self.assertEqual(c.collect(NOW,{},health),[])
            read.assert_not_called()
            self.assertEqual(c.collect(NOW,CFG,health),[])
            self.assertEqual(c.collect(NOW+dt.timedelta(hours=2),CFG,health),[])
            read.assert_called_once()
        with patch.object(c.reader,"run",return_value=dict(REPORT,jobs=[])):
            self.assertEqual(c.collect(NOW,CFG,{}),[])
