import datetime as dt
import unittest
from scripts.publish_jobs import normalise, format_job, telegram_entities, public_footer
from scripts.delivery_rules import public_batches
from unittest.mock import patch

NOW = dt.datetime(2026, 12, 15, 12, tzinfo=dt.timezone.utc)

def fixture(**kwargs):
    row = dict(jobTitle="Financial Analyst", companyName="Example Co", jobGeo="India",
               pubDate="2026-12-14T10:00:00Z", url="https://jobicy.com/jobs/123-example",
               jobDescription="<p>B.Com and MBA preferred</p>", jobType=["full-time"],
               jobLevel="Junior", id=123)
    row.update(kwargs)
    return row

class JobicyTests(unittest.TestCase):
    def test_india_and_format(self):
        job = normalise(fixture(), NOW)
        self.assertEqual(job["qualifications"], ["B.Com","MBA"])
        self.assertIn("Source: Jobicy", format_job(job))
        self.assertIn(job["link"], format_job(job))
    def test_global(self):
        self.assertIsNotNone(normalise(fixture(jobGeo="Anywhere"), NOW))
    def test_us_only(self):
        self.assertIsNone(normalise(fixture(jobGeo="USA"), NOW))
        self.assertIsNone(normalise(fixture(jobGeo="Anywhere", jobDescription="US only"), NOW))
    def test_ambiguous_region(self):
        self.assertIsNone(normalise(fixture(jobGeo="APAC"), NOW))
    def test_stale_or_expired(self):
        self.assertIsNone(normalise(fixture(pubDate="2026-12-01"), NOW))
        self.assertIsNone(normalise(fixture(expiryDate="2026-12-14"), NOW))
    def test_bad_role_link_or_fee(self):
        self.assertIsNone(normalise(fixture(jobTitle="Software Engineer"), NOW))
        self.assertIsNone(normalise(fixture(url="https://jobicy.com.example/jobs/123"), NOW))
        self.assertIsNone(normalise(fixture(jobDescription="Pay registration fee"), NOW))
    def test_duplicate_identity(self):
        self.assertEqual(normalise(fixture(), NOW)["key"],
                         normalise(fixture(id=124, url="https://jobicy.com/jobs/124-example"), NOW)["key"])

    @patch.dict("os.environ", {"CAREER_CHANNEL_URL": "https://t.me/examplecareers"})
    def test_channel_link_and_application_link(self):
        job = normalise(fixture(), NOW)
        message, jobs = public_batches([job, job], format_job, footer=public_footer())[0]
        entities = telegram_entities(message)
        encoded = message.encode("utf-16-le")
        def selected(entity):
            start = entity["offset"] * 2
            return encoded[start:start + entity["length"] * 2].decode("utf-16-le")
        links = [selected(e) for e in entities if e["type"] == "url"]
        self.assertEqual(links, [job["link"], job["link"], "https://t.me/examplecareers"])
        self.assertEqual(message.count("More verified commerce vacancies:"), 1)
        self.assertEqual(len(jobs), 2)
        self.assertEqual([selected(e) for e in entities if e["type"] == "bold"], [job["title"], job["title"]])

    @patch.dict("os.environ", {"CAREER_CHANNEL_URL": "https://t.me/examplecareers"})
    def test_preview_prefix_preserves_offsets(self):
        message = "PREVIEW ONLY\n\n" + format_job(normalise(fixture(), NOW))
        entity = next(e for e in telegram_entities(message) if e["type"] == "url")
        start = entity["offset"] * 2
        self.assertEqual(message.encode("utf-16-le")[start:start+entity["length"]*2].decode("utf-16-le"),
                         normalise(fixture(), NOW)["link"])

    def test_unrelated_alert_not_rewritten(self):
        self.assertEqual(telegram_entities("Career Agent: run failed."), [])

    def test_salary_disclosed(self):
        job = normalise(fixture(annualSalaryMin=600000,annualSalaryMax=800000,salaryCurrency="INR"), NOW)
        self.assertIn("Salary: ₹600,000–₹800,000/year",format_job(job))
    def test_salary_not_disclosed(self):
        self.assertNotIn("Salary:",format_job(normalise(fixture(),NOW)))
