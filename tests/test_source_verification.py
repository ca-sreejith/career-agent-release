import datetime as dt
import unittest
from scripts.source_verification import approved_boards, verified_current_jobs, verified_job

NOW=dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
CFG={"lever_employers":[{"slug":"Sprinto","company":"Sprinto","approved_for_publishing":True,"official_careers_evidence":"https://sprinto.com/contact-us/"},{"slug":"other","company":"Other","approved_for_publishing":False}]}

def job(**changes):
    j={"key":"1","company":"Sprinto","source":"Employer via Lever","source_board":"Sprinto","link":"https://jobs.lever.co/Sprinto/abc","date":"2026-12-14","posted_at":"2026-12-14T12:00:00Z","date_label":"Posted"}
    j.update(changes)
    return j

class SourceVerificationTests(unittest.TestCase):
    def test_approved_board(self):
        self.assertEqual([b["slug"] for b in approved_boards(CFG)],["Sprinto"])
        self.assertTrue(verified_job(job(),CFG,NOW))
    def test_reject_unverified(self):
        for j in [job(source="Jobicy"),job(source="Youth4work"),job(source_board="other",company="Other",link="https://jobs.lever.co/other/abc"),job(company="Fake"),job(link="https://jobs.lever.co.evil.example/Sprinto/abc"),job(link="https://jobs.lever.co/other/abc"),job(date_label="Checked"),job(posted_at="2026-12-01T12:00:00Z")]:
            self.assertFalse(verified_job(j,CFG,NOW),j)
    def test_no_current_collection_no_delivery(self):
        self.assertEqual(verified_current_jobs([],CFG,NOW),{})
        self.assertEqual(list(verified_current_jobs([job(),job(key="2",source="Jobicy")],CFG,NOW)),["1"])
    def test_missing_evidence_fails(self):
        cfg={"lever_employers":[{"slug":"Sprinto","company":"Sprinto","approved_for_publishing":True}]}
        self.assertFalse(verified_job(job(),cfg,NOW))
