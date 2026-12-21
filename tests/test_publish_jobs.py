import datetime as dt
import unittest
from scripts.publish_jobs import normalise, format_job, telegram_entities, telegram_payload, public_footer, telegram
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
        self.assertEqual(message.count("More jobs:"), 1)
        self.assertEqual(len(jobs), 2)
        self.assertEqual([selected(e) for e in entities if e["type"] == "bold"], [job["title"], job["title"]])

    @patch.dict("os.environ", {"CAREER_CHANNEL_URL": "https://t.me/examplecareers"})
    def test_preview_prefix_preserves_offsets(self):
        message = "PREVIEW ONLY\n\n" + format_job(normalise(fixture(), NOW))
        entity = next(e for e in telegram_entities(message) if e["type"] == "url")
        start = entity["offset"] * 2
        self.assertEqual(message.encode("utf-16-le")[start:start+entity["length"]*2].decode("utf-16-le"),
                         normalise(fixture(), NOW)["link"])

    @patch.dict("os.environ", {"CAREER_CHANNEL_URL": "https://t.me/examplecareers"})
    def test_mobile_render_keeps_original_destinations_and_short_text(self):
        job=normalise(fixture(),NOW)
        job.update(title="Senior Consultant | Microsoft Power Platforms | Ahmedabad | Emerging ERP Solutions",
                   company="Deloitte",geo="Ahmedabad, IN",remote=False,level="See employer listing",
                   qualifications=["Any graduate"],kind="See listing",
                   source="Official employer careers",
                   link="https://southasiacareers.deloitte.com/job/Ahmedabad-Senior-Consultant-Microsoft-Power-Platforms-Ahmedabad-Emerging-ERP-Solutions/62521744/")
        second=dict(job,title="Consultant – Treasury 💼",link=job["link"].replace("62521744","62522044"))
        raw,included=public_batches([job,second],format_job,footer=public_footer(),max_jobs=5)[0]
        message,entities=telegram_payload(raw)
        self.assertEqual(len(included),2)
        self.assertNotIn("southasiacareers.deloitte.com",message)
        self.assertIn("Experience: Not confirmed — see listing",message)
        self.assertNotIn("#CommerceJobs",message)
        self.assertNotIn("────────",message)
        self.assertNotIn("| Ahmedabad |",message)
        self.assertIn("Deloitte · Ahmedabad, India",message)
        self.assertIn("Qualifications mentioned: Any graduate",message)
        self.assertIn("Posted: 14 Dec 2026",message)
        self.assertIn("Source: Deloitte Careers · Apply ↗",message)
        self.assertLess(message.index("💼 Senior Consultant"),
                        message.index("Qualifications mentioned: Any graduate"))
        self.assertEqual(message.count("More jobs: https://t.me/examplecareers"),1)
        data=message.encode("utf-16-le")
        def selected(e):
            start=e["offset"]*2
            return data[start:start+e["length"]*2].decode("utf-16-le")
        self.assertEqual([(selected(e),e["url"]) for e in entities if e["type"]=="text_link"],
                         [("Apply ↗",job["link"]),("Apply ↗",second["link"])])
        self.assertEqual([selected(e) for e in entities if e["type"]=="bold"],
                         ["Senior Consultant | Microsoft Power Platforms | Emerging ERP Solutions",second["title"]])
        self.assertEqual([selected(e) for e in entities if e["type"]=="url"],["https://t.me/examplecareers"])
        self.assertLess(len(message),len(raw))

    @patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "test-token"})
    @patch("scripts.publish_jobs.urlopen")
    def test_send_uses_rendered_text_and_native_link(self, urlopen):
        import io, json
        from urllib.parse import parse_qs
        job=normalise(fixture(),NOW)
        urlopen.return_value.__enter__.return_value=io.BytesIO(b'{"ok":true}')
        telegram("test-chat",format_job(job))
        request=urlopen.call_args.args[0]
        payload=parse_qs(request.data.decode())
        self.assertNotIn(job["link"],payload["text"][0])
        self.assertIn("Source: Jobicy · Apply ↗",payload["text"][0])
        self.assertEqual([e["url"] for e in json.loads(payload["entities"][0]) if e["type"]=="text_link"],[job["link"]])
        self.assertEqual(payload["disable_web_page_preview"],["true"])

    def test_ordinary_admin_message_unchanged(self):
        self.assertEqual(telegram_payload("Career Agent: run failed."),("Career Agent: run failed.",[]))

    def test_private_digest_keeps_existing_link_label(self):
        url = "https://example.com/jobs/123"
        message, entities = telegram_payload("CA alert\nApply / full eligibility: " + url)
        self.assertEqual(message, "CA alert\nView vacancy & apply")
        self.assertEqual(entities, [{"type":"text_link", "offset":9,
                                    "length":20, "url":url}])

    def test_source_labels_preserve_provenance(self):
        job = normalise(fixture(), NOW)
        for source, board, company, expected in [
            ("Official employer careers", "ey", "EY", "EY Careers"),
            ("Official employer browser careers", "pwc_ac", "PwC Acceleration Centres", "PwC AC Careers"),
            ("Official employer browser careers", "kpmg_kgs_public", "KPMG Global Services", "KPMG KGS Careers"),
            ("Official expansion careers", "bdo", "BDO", "BDO Careers"),
            ("Employer via Lever", "paytm", "Paytm", "Paytm Careers (Lever)"),
            ("Employer via SmartRecruiters", "wns", "WNS", "WNS Careers (SmartRecruiters)"),
            ("LinkedIn (permitted record)", "", "Example Co", "LinkedIn (permitted record)"),
            ("Naukri (unverified lead)", "", "Example Co", "Naukri (unverified lead)"),
            ("", "", "Example Co", "Not stated"),
        ]:
            with self.subTest(source=source, board=board):
                message, _ = telegram_payload(format_job(dict(job, source=source, source_board=board, company=company)))
                self.assertIn("Source: " + expected + " · Apply ↗", message)

    def test_first_line_contains_qualifications_and_experience_without_inference(self):
        job = dict(normalise(fixture(), NOW), qualifications=["CA", "MBA"], level="0–1 years")
        message, _ = telegram_payload(format_job(job))
        self.assertTrue(message.splitlines()[0].startswith("💼 "))
        self.assertIn("Qualifications mentioned: CA, MBA",message)
        self.assertIn("Experience: 0–1 years",message)
        self.assertNotIn("Qualified CA", message)
        message, _ = telegram_payload(format_job(dict(job, qualifications=[], level="See listing")))
        self.assertTrue(message.startswith("💼 "))
        self.assertIn("Experience: Not confirmed", message)

    def test_mobile_group_cap(self):
        job=normalise(fixture(),NOW)
        batches=public_batches([dict(job,key=str(i)) for i in range(80)],format_job,limit=15,max_jobs=5)
        self.assertEqual(len(batches),15)
        self.assertTrue(all(len(jobs)<=5 for _,jobs in batches))
        self.assertEqual(sum(len(jobs) for _,jobs in batches),75)

    def test_unrelated_alert_not_rewritten(self):
        self.assertEqual(telegram_entities("Career Agent: run failed."), [])

    def test_salary_disclosed(self):
        job = normalise(fixture(annualSalaryMin=600000,annualSalaryMax=800000,salaryCurrency="INR"), NOW)
        self.assertIn("Salary: ₹600,000–₹800,000/year",format_job(job))
    def test_salary_not_disclosed(self):
        self.assertNotIn("Salary:",format_job(normalise(fixture(),NOW)))
