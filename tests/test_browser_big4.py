import datetime as dt
import unittest
from scripts.browser_big4 import exact_date,text_detail,safe_redirect,pilot_index,PWC_INDIA_INDEXES,detail_diagnostics
NOW=dt.datetime(2026,12,16,12,tzinfo=dt.timezone.utc)
URL="https://ejgk.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3/job/123"
TEXT="Associate\nPosting Date\n12/15/2026\nLocations\nKochi, Kerala, India\nQualifications\nChartered Accountant required\nApply Now"
class BrowserBig4Tests(unittest.TestCase):
    def test_explicit_date(self):
        self.assertEqual(exact_date("12/15/2026"),"2026-12-15")
        self.assertEqual(exact_date("Posted yesterday"),"")
    def test_rendered_detail(self):
        j=text_detail("kpmg_kgs_public",URL,"Associate",TEXT,NOW)
        self.assertTrue(j["ca_required"])
        self.assertEqual(j["date"],"2026-12-15")
        self.assertIsNone(text_detail("kpmg_kgs_public",URL,"Different",TEXT,NOW))
        self.assertIsNone(text_detail("kpmg_kgs_public",URL,"Associate",TEXT.replace("12/15/2026","Yesterday"),NOW))
        self.assertIsNone(text_detail("kpmg_kgs_public",URL,"Associate",TEXT.replace("Kochi, Kerala, India","London, UK"),NOW))
    def test_oracle_actual_date_and_location_formats(self):
        text="Associate\nJob Identification 123\nPosting Date 12/15/2026, 09:58 AM\nLocations Kochi, Kerala, IN\nApply Before 12/18/2026, 06:30 PM\nQualifications\nChartered Accountant required\nApply Now"
        job=text_detail("kpmg_kgs_public",URL,"Associate",text,NOW)
        self.assertTrue(job)
        self.assertEqual(job["source_job_id"],"123")
        self.assertIsNone(text_detail("kpmg_kgs_public",URL,"Associate",text.replace("12/18/2026","12/15/2026"),NOW))
        self.assertIsNone(text_detail("kpmg_kgs_public",URL,"Associate",text.replace("Job Identification 123","Job Identification 999"),NOW))
    def test_redirect_scope(self):
        self.assertFalse(safe_redirect("https://other.example/jobs","ejgk.fa.em2.oraclecloud.com","User-agent: *\nDisallow:"))
        self.assertFalse(safe_redirect(URL,"ejgk.fa.em2.oraclecloud.com","User-agent: *\nDisallow: /hcmUI/"))

    def test_pwc_index_rotation(self):
        indexes={pilot_index("pwc_ac",NOW+dt.timedelta(hours=2*i)) for i in range(3)}
        self.assertEqual(indexes,set(PWC_INDIA_INDEXES))
        self.assertIn("oraclecloud.com",pilot_index("kpmg_kgs_public",NOW))
    def test_structured_diagnostics(self):
        markup='''<script type="application/ld+json">{"@type":"JobPosting","title":"Associate","datePosted":"2026-12-15","hiringOrganization":{"name":"PwC"},"jobLocation":{"address":{"addressCountry":"IN","addressLocality":"Kochi"}},"description":"Qualifications: Chartered Accountant required"}</script>'''
        result=detail_diagnostics(markup,"Associate","Associate")
        self.assertTrue(result["structured_india_location"])
        self.assertTrue(result["structured_qualification"])
        self.assertTrue(result["structured_date"])
        self.assertFalse(result["visible_posting_date"])
