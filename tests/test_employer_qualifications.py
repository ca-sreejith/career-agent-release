import datetime as dt
import unittest
from scripts.employer_qualifications import classify
from scripts.professional_firms_preview import extract
from scripts.priority_jobs import private_match_reason

class EmployerQualificationTests(unittest.TestCase):
    def test_ey_platforms_source_excerpt(self):
        # Source: https://careers.ey.com/ey/job/Gurugram-Senior-Manager-Tech-Consulting-National-CNS-TC-Platforms-Gurgaon-HR-122003/1466223133/
        # Reconstructed qualification excerpt, not a captured HTML page.
        title="Senior Manager - Tech Consulting - National - CNS - TC - Platforms - Gurgaon"
        result=classify(title,"<p>Qualification</p><ul><li>Chartered Accountant (CA)</li></ul>")
        self.assertEqual(result["qualifications"],["CA"])
        self.assertTrue(result["ca_required"])
        self.assertTrue(private_match_reason({"title":title,"source":"Official employer careers",**result},{}))
    def test_ey_kochi_alternatives(self):
        # EY Tax ACR - PTP - Tax Senior, posting 1465895433 (14 Dec 2026).
        r=classify("Tax ACR - PTP - Tax Senior","<p>Qualifications</p><li>B.Com/M.Com/ACCA/CA inter/MBA Finance</li>")
        self.assertEqual(set(r["qualifications"]),{"B.Com","M.Com","ACCA","CA","MBA"})
        self.assertFalse(r["ca_required"])
    def test_unrelated_and_degree(self):
        self.assertFalse(classify("Software Engineer","<p>Qualifications: B.Tech required.</p>")["qualifications"])
        self.assertFalse(classify("Analyst","Work with chartered accountants")["qualifications"])
        self.assertIn("Any graduate",classify("Operations Associate","Qualifications: Any graduate")["qualifications"])
        self.assertFalse(classify("Analyst","Qualifications: CA preferred")["ca_required"])
    def test_explicit_credential_before_experience_is_not_incidental(self):
        value = classify("Corporate Tax (CA Fresher)", "Your profile\nQualified Chartered Accountant (CA), preferably qualified in 2025 or 2026, with 0–1 year of experience in corporate/direct taxation.")
        self.assertEqual(value["qualifications"], ["CA"])
        # Public eligibility is recovered; private mandatory-CA remains
        # conservative because the sentence contains an alternative year.
        self.assertFalse(value["ca_required"])
        for text in ("Work with chartered accountants", "Experience in Chartered Accountant recruitment",
                     "Work with CA required for project support", "Experience with MBA professionals"):
            self.assertEqual(classify("Analyst", text)["qualifications"], [])
        self.assertIn("Commerce degree", classify("Finance Analyst", "Bachelor's degree in finance and 3 years of experience in ledger accounting")["qualifications"])
        self.assertFalse(classify("Analyst", "Qualifications: CA not required; experience in reporting")["ca_required"])

    def test_index_includes_technical_title(self):
        page="https://careers.ey.com/ey/search/"
        markup='<table><tr><td><a href="/ey/job/Gurugram-Tech-Consulting/1466223133/">Software Engineer</a></td><td>Gurugram, HR, IN</td><td>Dec 15, 2026</td></tr></table>'
        self.assertEqual(extract(markup,page,"EY",dt.date(2026,12,16)),[])
        self.assertEqual(len(extract(markup,page,"EY",dt.date(2026,12,16),qualification_first=True)),1)
