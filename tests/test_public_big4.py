import datetime as dt
import json
import unittest
from scripts.public_big4 import index_links,listing_link,normalise_detail
from scripts.source_verification import verified_job
NOW=dt.datetime(2026,12,16,8,tzinfo=dt.timezone.utc)
URL="https://www.pwc.in/careers/experienced-jobs.html?wdcountry=IND&wdjobreqid=123WD"
class PublicBig4Tests(unittest.TestCase):
    def test_index_only_same_host_and_requisition(self):
        html=f'<a href="{URL}">Associate</a><a href="https://evil.example/careers/experienced-jobs.html?wdjobreqid=1">Fake</a><a href="/careers/experienced-jobs.html">Home</a>'
        self.assertEqual(index_links("pwc_india_public",html),{URL:"Associate"})
    def test_pwc_table_description_link(self):
        link="https://www.pwc.in/in/en/careers/experienced-jobs/description.html?wdjobreqid=123WD&wdcountry=IND"
        html=f'<table><tr><td>Tax Associate</td><td>Bangalore</td><td><a href="{link}">Apply</a></td></tr></table>'
        self.assertEqual(index_links("pwc_india_public",html),{link:"Tax Associate"})
    def test_detail_qualification_first(self):
        row={"@type":"JobPosting","title":"Associate","url":URL,"hiringOrganization":{"name":"PwC"},"datePosted":"2026-12-15","jobLocation":{"address":{"addressCountry":"IN","addressLocality":"Kochi"}},"description":"<p>Qualifications: Chartered Accountant required</p>"}
        def markup(r):
            return '<script type="application/ld+json">'+json.dumps(r)+'</script>'
        j=normalise_detail("pwc_india_public",URL,"Associate",markup(row),NOW)
        self.assertTrue(j["ca_required"])
        self.assertFalse(verified_job(j,{},NOW))
        for bad in [{**row,"datePosted":None},{**row,"datePosted":"2026-12-01"},{**row,"title":"Different"},{**row,"hiringOrganization":{"name":"Different"}}]:
            self.assertIsNone(normalise_detail("pwc_india_public",URL,"Associate",markup(bad),NOW))
    def test_pwc_ac_aliases_and_identity(self):
        link="https://jobs-ta.pwc.com/global/en/job/123WD/Audit-Associate"
        canonical="https://jobs-ta.pwc.com/global/en/job/PACPACGLOBAL123WDEXTERNALENGLOBAL/Audit-Associate"
        row={"@type":"JobPosting","title":"Audit Associate","url":canonical,"hiringOrganization":{"name":"PricewaterhouseCoopers"},"datePosted":"2026-12-15","jobLocation":{"address":{"addressCountry":"IN","addressLocality":"Kochi"}},"description":"<p>What You Must Have</p><p>Chartered Accountant</p>"}
        def mk(r): return '<script type="application/ld+json">'+json.dumps(r)+'</script>'
        j=normalise_detail("pwc_ac",link,"Audit Associate",mk(row),NOW)
        self.assertIsNotNone(j)
        self.assertEqual(j["key"],"public_big4:pwc_ac:123WD")
        self.assertIsNone(normalise_detail("pwc_ac",link,"Audit Associate",mk(dict(row,url=canonical.replace("123WD","456WD"))),NOW))
        unnamed=dict(row,hiringOrganization={"@type":"Organization","logo":"https://jobs-ta.pwc.com/logo.png"})
        self.assertIsNotNone(normalise_detail("pwc_ac",link,"Audit Associate",mk(unnamed),NOW))
        self.assertIsNone(normalise_detail("pwc_ac",link,"Audit Associate",mk(dict(unnamed,hiringOrganization={"name":"Other employer"})),NOW))
        self.assertIsNone(normalise_detail("pwc_ac",link,"Audit Associate",mk(dict(unnamed,datePosted=None)),NOW))
        self.assertIsNone(normalise_detail("pwc_ac",link,"Audit Associate",mk(dict(unnamed,hiringOrganization={"@type":"Organization","legalName":"Other employer"})),NOW))
    def test_usi_and_oracle_identity(self):
        self.assertTrue(listing_link("deloitte_usi","/careersusi/JobDetail/Associate/123"))
        self.assertFalse(listing_link("deloitte_usi","https://other.com/careersusi/JobDetail/Associate/123"))
        self.assertFalse(listing_link("kpmg_kgs_public","/hcmUI/CandidateExperience/en/sites/CX_3001/job/123"))

class RecoveryLinkTests(unittest.TestCase):
    def test_exact_workday_and_yello_links(self):
        from scripts.public_big4 import listing_link,requisition_id
        workday="https://pwc.wd3.myworkdayjobs.com/Global_Experienced_Careers/job/Gurugram/Tax_701101WD-5"
        self.assertEqual(listing_link("pwc_workday_public",workday),workday)
        self.assertEqual(requisition_id("pwc_workday_public",workday),"701101WD-5")
        self.assertFalse(listing_link("pwc_workday_public",workday+"/apply"))
        self.assertFalse(listing_link("pwc_workday_public",workday.replace("Global_Experienced_Careers","Other")))
        yello="https://eyglobal.yello.co/jobs/zaxAUt-yTQDVpvtIXshfEQ?job_board_id=c1riT--B2O-KySgYWsZO1Q"
        self.assertEqual(listing_link("ey_early_yello",yello),yello)
        self.assertFalse(listing_link("ey_early_yello",yello.replace("c1riT--B2O-KySgYWsZO1Q","unrelated")))
