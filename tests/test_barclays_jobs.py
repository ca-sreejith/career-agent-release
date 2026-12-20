import datetime as dt
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import barclays_jobs as adapter
from scripts.source_verification import verified_job
from scripts.quality_control import review
from scripts.publish_jobs import configured_sources
from scripts.barclays_india_preview import FINANCE_INDEX

NOW = dt.datetime(2026,12,20,5,tzinfo=dt.timezone.utc)
CFG = {"barclays_india":{"enabled":True,"approved_for_publishing":True,"company":"Barclays","official_careers_evidence":FINANCE_INDEX},
       "sources":[{"id":"barclays_india","enabled":True,"publish":True,"interval_hours":2}]}
JOB = {"key":"barclays:jr-123","requisition_id":"JR-123","company":"Barclays","title":"Tax Analyst",
       "geo":"Pune, India","link":"https://search.jobs.barclays/job/pune/tax-analyst/13015/123456",
       "date":"2026-12-19","posted_at":"2026-12-19","qualifications":["CA"],"level":"See listing","kind":"Permanent"}
REPORT = {"pages":1,"cards":2,"checked":1,"outcomes":{"verified":1},"jobs":[JOB]}

class BarclaysProductionTests(unittest.TestCase):
    def test_live_adapter_gate_and_delivery_integration(self):
        state={}
        with patch.object(adapter.reader,"preview",return_value=REPORT) as collector:
            name, getter = configured_sources("publish",CFG,state,NOW)[0]
            jobs=getter(NOW)
        collector.assert_called_once_with(NOW,pages=3,checks=16,finance=True)
        self.assertEqual(name,"barclays_india")
        self.assertEqual(len(jobs),1)
        self.assertEqual(state["adapter_health"][name][name]["status"],"partial")
        passed, counts = review(jobs,CFG,state,NOW)
        self.assertEqual(counts["tier_A"],1)
        self.assertIn(JOB["key"],passed)
        self.assertFalse(verified_job(dict(jobs[0],source_posting_id="999"),CFG,NOW))
        self.assertFalse(verified_job(dict(jobs[0],posted_at="2026-11-19"),CFG,NOW))
        self.assertFalse(verified_job(dict(jobs[0],company="Other"),CFG,NOW))
        self.assertFalse(verified_job(dict(jobs[0],source="Barclays India preview"),CFG,NOW))
        self.assertFalse(verified_job(jobs[0],{},NOW))

    def test_no_approval_no_fetch_and_restriction_cooldown(self):
        health={}
        with patch.object(adapter.reader,"preview") as getter:
            self.assertEqual(adapter.collect(NOW,{},health),[])
            getter.assert_not_called()
            getter.side_effect=HTTPError(FINANCE_INDEX,429,"restricted",None,None)
            self.assertEqual(adapter.collect(NOW,CFG,health),[])
            self.assertEqual(health["barclays_india"]["status"],"restricted")
            self.assertEqual(adapter.collect(NOW+dt.timedelta(hours=2),CFG,health),[])
            getter.assert_called_once()
            self.assertEqual(health["barclays_india"]["status"],"cooldown")

    def test_empty_live_collection_never_emits_previous_jobs(self):
        with patch.object(adapter.reader,"preview",return_value=dict(REPORT,jobs=[])):
            self.assertEqual(adapter.collect(NOW,CFG,{}),[])
