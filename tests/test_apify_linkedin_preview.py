import datetime as dt
import unittest

from scripts.apify_linkedin_preview import evaluate, normalise, posting_date
from scripts.publish_jobs import format_job, telegram_payload
from scripts.source_verification import verified_job

NOW = dt.datetime(2026, 12, 21, 6, tzinfo=dt.timezone.utc)


def example(**changes):
    # Synthetic example using publicly documented field names, not live data.
    return dict({"id": "123456",
                 "link": "https://www.linkedin.com/jobs/view/finance-analyst-123456?trk=demo",
                 "title": "Finance Analyst", "companyName": "Example Employer",
                 "location": "Bengaluru, India", "postedAt": "2026-12-20",
                 "descriptionHtml": "<p>Qualifications: Chartered Accountant required</p><p>0–2 years of relevant experience</p>",
                 "employmentType": "Full-time", "seniorityLevel": "Associate",
                 "jobPosterName": "PRIVATE NAME", "jobPosterProfileUrl": "PRIVATE PROFILE",
                 "applyUrl": "https://example.com/jobs/123"}, **changes)


class ApifyLinkedInPreviewTests(unittest.TestCase):
    def test_normalisation_and_privacy(self):
        job, reason = normalise(example(), NOW)
        self.assertEqual(reason, "candidate")
        self.assertEqual(job["key"], "linkedin:123456")
        self.assertEqual(job["qualifications"], ["CA"])
        self.assertEqual(job["level"], "0–2 years of relevant experience")
        self.assertTrue(job["ca_required"])
        self.assertEqual(job["link"], "https://www.linkedin.com/jobs/view/123456/")
        self.assertNotIn("PRIVATE", str(job))
        self.assertNotIn("descriptionHtml", job)
        self.assertEqual(job["source"], "LinkedIn (unverified lead)")
        self.assertFalse(verified_job(job, {}, NOW))
        message, _ = telegram_payload(format_job(job))
        self.assertIn("Source: LinkedIn (unverified lead) · Apply ↗", message)

    def test_dates_and_expiry(self):
        for changes in ({"postedAt": "2026-12-01"}, {"postedAt": ""},
                        {"postedAt": "2026-12-22"}, {"postedAtTimestamp": "2026-12-19T01:00:00Z"},
                        {"expireAt": "2026-12-20T00:00:00Z"}, {"expireAt": "unknown"}):
            with self.subTest(changes=changes):
                self.assertIsNone(normalise(example(**changes), NOW)[0])
        stamp = int(dt.datetime(2026,12,20,4,tzinfo=dt.timezone.utc).timestamp()*1000)
        self.assertEqual(posting_date(example(postedAtTimestamp=stamp), NOW),
                         ("2026-12-20T04:00:00+00:00", "2026-12-20"))
        self.assertEqual(posting_date(example(), NOW), ("2026-12-20", "2026-12-20"))

    def test_relevance_and_identity(self):
        for changes in ({"id": "999"}, {"link": "https://linkedin.com.example/jobs/view/123456"},
                        {"location": "London, UK"}, {"status": "closed"},
                        {"title": "Software Developer"},
                        {"title": "Microsoft Power Platforms Consultant",
                         "descriptionHtml": "<p>Qualifications: Any graduate</p>"},
                        {"descriptionHtml": "<p>Work with chartered accountants</p>"},
                        {"descriptionHtml": ""}, {"companyName": ""}):
            with self.subTest(changes=changes):
                self.assertIsNone(normalise(example(**changes), NOW)[0])

    def test_deduplication_and_reporting(self):
        rows = [example(), example(link="https://www.linkedin.com/jobs/view/123456"),
                example(postedAt="2026-12-01"), example(location="London, UK")]
        candidates, counts = evaluate(rows, NOW)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(counts, {"received":4,"candidate":1,"duplicate":1,
                                  "stale_or_unknown_date":1,"non_india_or_unknown_location":1})

    def test_preferred_ca_is_not_mandatory(self):
        job, _ = normalise(example(descriptionHtml="<p>Qualifications: CA preferred or MBA</p>"), NOW)
        self.assertFalse(job["ca_required"])

    def test_untrusted_application_url_is_not_used(self):
        job, _ = normalise(example(applyUrl="javascript:alert(1)"), NOW)
        self.assertNotIn("unverified_direct", job)
        self.assertTrue(job["link"].startswith("https://www.linkedin.com/jobs/view/"))
