import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts import browser_collection as bc
from scripts.source_verification import verified_job
from scripts.quality_control import tier
NOW=dt.datetime(2026,12,19,12,tzinfo=dt.timezone.utc)
CFG={"public_big4_employers":[{"id":"pwc_ac","enabled":True,"approved_for_publishing":True,
     "official_careers_evidence":"https://jobs-ta.pwc.com/global/en/ACs-in-India-Careers-FAQ"}]}
JOB={"key":"public_big4:pwc_ac:123WD","source":bc.SOURCE,"source_board":"pwc_ac","source_job_id":"123WD",
     "company":"PwC Acceleration Centres","date":"2026-12-18","posted_at":"2026-12-18","link":"https://jobs-ta.pwc.com/global/en/job/123WD/Tax-Associate",
     "title":"Tax Associate","qualifications":["CA"],"geo":"Bangalore, India"}
class BrowserCollectionTests(unittest.TestCase):
    def test_registry_and_identity(self):
        self.assertTrue(verified_job(JOB,CFG,NOW))
        self.assertEqual(tier(JOB),"A")
        for j in (dict(JOB,source_job_id="456WD"),dict(JOB,link="https://evil.example/global/en/job/123WD/Tax-Associate"),
                  dict(JOB,company="Fake"),dict(JOB,date="2026-12-01",posted_at="2026-12-01")):
            self.assertFalse(verified_job(j,CFG,NOW))
        self.assertFalse(verified_job(JOB,{},NOW))
    def test_artifact_freshness_and_restriction(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"big4-current.json"
            with patch.object(bc,"PATH",p):
                health={}
                payload={"at":NOW.isoformat(),"results":{"pwc_ac":{"status":"validated","candidates":137,"details":1,"matches":1,"jobs":[JOB]}}}
                p.write_text(json.dumps(payload))
                self.assertEqual(bc.collect(NOW,CFG,health),[JOB])
                self.assertFalse(health["pwc_ac"]["window_verified"])
                payload["results"]["pwc_ac"]["status"]="access_restricted"
                p.write_text(json.dumps(payload))
                self.assertEqual(bc.collect(NOW,CFG,health),[])
                with self.assertRaises(RuntimeError):
                    bc.collect(NOW+dt.timedelta(hours=1),CFG,health)

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.board={"id":"kpmg_kgs_public","enabled":False,"approved_for_publishing":False,
                    "recovery_probe":True,"official_careers_evidence":"https://kpmg.com/in/en/careers.html"}
        self.cfg={"public_big4_employers":[CFG["public_big4_employers"][0],self.board]}

    def test_only_one_due_recovery_and_24h_cooldown(self):
        selected,reports=bc.recovery_plan(self.cfg,{},NOW)
        self.assertEqual(selected,"kpmg_kgs_public")
        prior={"kpmg_kgs_public":{"last_attempt":NOW.isoformat(),"last_status":"access_restricted"}}
        selected,reports=bc.recovery_plan(self.cfg,prior,NOW+dt.timedelta(hours=2))
        self.assertIsNone(selected)
        self.assertEqual(reports["kpmg_kgs_public"]["status"],"recovery_cooldown")
        self.assertEqual(reports["kpmg_kgs_public"]["last_status"],"access_restricted")
        self.assertEqual(bc.recovery_plan(self.cfg,prior,NOW+dt.timedelta(hours=24))[0],"kpmg_kgs_public")
        self.board["recovery_not_before"]=(NOW+dt.timedelta(hours=25)).isoformat()
        self.assertIsNone(bc.recovery_plan(self.cfg,{},NOW)[0])

    def test_recovery_never_publishes_even_if_artifact_has_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"big4-current.json"
            with patch.object(bc,"PATH",p):
                health={}
                fake=dict(JOB,source_board="kpmg_kgs_public",
                          company="KPMG Global Services",source_job_id="123",
                          key="public_big4:kpmg_kgs_public:123",link="https://ejgk.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3/job/123")
                p.write_text(json.dumps({"at":NOW.isoformat(),"results":{
                    "kpmg_kgs_public":{"status":"validated","jobs":[fake],"matches":1},
                    "pwc_ac":{"status":"validated","jobs":[JOB],"matches":1}}}))
                self.assertEqual(bc.collect(NOW,self.cfg,health),[JOB])
                self.assertFalse(verified_job(fake,self.cfg,NOW))
                self.assertFalse(health["kpmg_kgs_public"]["window_verified"])

    def test_kgs_recovery_targets_observed_seven_day_facet(self):
        from scripts.browser_big4 import pilot_index
        u=pilot_index("kpmg_kgs_public",NOW)
        self.assertIn("/sites/CX_3/jobs?",u)
        self.assertIn("selectedPostingDatesFacet=7",u)
        self.assertNotIn("wday/cxs",u)
