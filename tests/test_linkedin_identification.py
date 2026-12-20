import datetime as dt
import unittest
from scripts.linkedin_identification import job_id, normalise, identify_records

NOW=dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
def row(**changes):
    r={"job_url":"https://www.linkedin.com/jobs/view/finance-analyst-123456/?trk=abc",
       "id":"li-123456","title":"Finance Analyst","company_name":"Example Ltd",
       "location":"Kochi, India","date_posted":"2026-12-14",
       "description":"Qualifications: Chartered Accountant required"}
    r.update(changes)
    return r

class LinkedInIdentificationTests(unittest.TestCase):
    def test_url_and_urn_agree(self):
        self.assertEqual(job_id(row()["job_url"],"urn:li:jobPosting:123456"),"123456")
        self.assertIsNone(job_id(row()["job_url"],"urn:li:jobPosting:999"))
        self.assertIsNone(job_id("https://linkedin.com.example/jobs/view/123456"))
    def test_normalise(self):
        j=normalise(row(),NOW)
        self.assertEqual(j["key"],"linkedin:123456")
        self.assertTrue(j["ca_required"])
        self.assertEqual(j["date"],"2026-12-14")
    def test_tracking_independent(self):
        jobs=identify_records([row(),row(job_url="https://in.linkedin.com/jobs/view/123456/?trk=other")],NOW)
        self.assertEqual(len(jobs),1)
    def test_unknown_and_stale(self):
        self.assertIsNone(normalise(row(date_posted=None),NOW))
        self.assertIsNone(normalise(row(date_posted="2026-12-07"),NOW))
    def test_private_evidence(self):
        self.assertFalse(normalise(row(description="CA preferred or MBA"),NOW)["ca_required"])
    def test_foreign_and_mismatch(self):
        self.assertIsNone(normalise(row(location="London, UK"),NOW))
        self.assertIsNone(normalise(row(id="li-987654"),NOW))
