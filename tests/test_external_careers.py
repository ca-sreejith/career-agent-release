import datetime as dt
import unittest
from scripts.external_careers import workday_normalise,oracle_normalise,oracle_rows,approved_link
from scripts.source_verification import verified_job
NOW=dt.datetime(2026,12,16,12,tzinfo=dt.timezone.utc)
def wd_row():
    return {"externalPath":"/job/Bengaluru/Technology-Consultant_123WD","title":"Technology Consultant","locationsText":"Bengaluru, India","postedOn":"Posted Yesterday"}
def wd_detail(**kw):
    d={"title":"Technology Consultant","location":"Bengaluru, India","jobReqId":"123WD","startDate":"2026-12-15","jobDescription":"<p>Education: CA or MBA</p>","timeType":"Full time"}
    d.update(kw)
    return {"jobPostingInfo":d}
def or_row():
    return {"Id":"12345","Title":"Associate","PrimaryLocation":"Kochi, India","PostedDate":"2026-12-15"}
def or_detail(**kw):
    d={"Id":"12345","Title":"Associate","PrimaryLocation":"Kochi, India","ExternalPostedStartDate":"2026-12-15","ExternalQualificationsStr":"Chartered Accountant required"}
    d.update(kw)
    return {"items":[d]}
class ExternalCareersTests(unittest.TestCase):
    def test_workday_explicit_qualifications(self):
        j=workday_normalise("pwc_india",wd_row(),wd_detail(),NOW)
        self.assertEqual(set(j["qualifications"]),{"CA","MBA"})
        self.assertFalse(j["ca_required"])
        self.assertFalse(verified_job(j,{},NOW))
    def test_workday_freshness_and_identity(self):
        for d in [wd_detail(startDate=None),wd_detail(startDate="2026-12-01"),wd_detail(jobReqId="fake"),wd_detail(endDate="2026-12-14"),wd_detail(jobDescription="B.Tech only")]:
            self.assertIsNone(workday_normalise("pwc_india",wd_row(),d,NOW))
    def test_oracle(self):
        j=oracle_normalise("kpmg_kgs",or_row(),or_detail(),NOW)
        self.assertTrue(j["ca_required"])
        self.assertTrue(approved_link("kpmg_kgs",j["link"]))
        self.assertEqual(j["company"],"KPMG Global Services")
        self.assertFalse(verified_job(j,{},NOW))
        self.assertEqual(oracle_rows({"items":[{"requisitionList":[or_row()]}]}),[or_row()])
    def test_oracle_reject_mismatch(self):
        for d in [or_detail(Id="999"),or_detail(ExternalPostedStartDate=None),or_detail(ExternalPostedStartDate="2026-12-14"),or_detail(ExternalPostedEndDate="2026-12-14"),or_detail(PrimaryLocation="London, UK")]:
            self.assertIsNone(oracle_normalise("kpmg_kgs",or_row(),d,NOW))
