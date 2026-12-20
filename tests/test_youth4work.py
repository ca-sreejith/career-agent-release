import datetime as dt
import unittest
from scripts.youth4work import normalise
from scripts.publish_jobs import format_job

NOW = dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)

def fixture(**changes):
    row = dict(id=123,title="Accounts Assistant",company="Example Ltd",city="Kochi",
               posted="2026-12-14",url="https://www.cos.youth4work.com/Example/jobs/123-Accounts-Assistant",
               type="full-time",experienceYears="0 - 2",courses=["B.Com"],salaryLakhsPerYear="3-4")
    row.update(changes)
    return row

class IndiaSourceTests(unittest.TestCase):
    def test_local_job(self):
        job = normalise(fixture(),NOW)
        self.assertEqual(job["geo"],"Kochi")
        self.assertEqual(job["qualifications"],["B.Com"])
        self.assertIn("Source: Youth4work",format_job(job))
        self.assertIn("₹3-4 lakh/year",format_job(job))
        self.assertNotIn("Remote —",format_job(job))
    def test_noncommerce(self):
        self.assertIsNone(normalise(fixture(title="Software Engineer"),NOW))
    def test_stale(self):
        self.assertIsNone(normalise(fixture(posted="2026-11-15"),NOW))
    def test_bad_link(self):
        self.assertIsNone(normalise(fixture(url="https://youth4work.com.bad.com/jobs/123"),NOW))
    def test_fee(self):
        self.assertIsNone(normalise(fixture(description="Registration fee required"),NOW))
    def test_missing_salary(self):
        self.assertNotIn("Salary:",format_job(normalise(fixture(salaryLakhsPerYear=None),NOW)))
    def test_fingerprint(self):
        self.assertEqual(normalise(fixture(),NOW)["key"],normalise(fixture(id=456),NOW)["key"])
