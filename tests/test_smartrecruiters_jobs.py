import datetime as dt
import unittest
from scripts.smartrecruiters_jobs import normalise, posting_url, valid_index
from scripts.source_verification import verified_job

NOW=dt.datetime(2026,12,16,4,tzinfo=dt.timezone.utc)
BOARD={"slug":"WNSGlobalServices144","company":"WNS Global Services",
       "approved_for_publishing":True,"official_careers_evidence":"https://www.wnscareers.com/global-location/india"}
URL="https://jobs.smartrecruiters.com/WNSGlobalServices144/123456-finance-analyst"
def row(**kw):
    r={"id":"123456","name":"Finance Analyst","company":{"identifier":BOARD["slug"],"name":BOARD["company"]},
       "location":{"country":"IN","city":"Kochi","region":"Kerala"},
       "releasedDate":"2026-12-15T12:00:00Z"}
    r.update(kw)
    return r
def detail(**kw):
    r=row(postingUrl=URL,active=True,
          jobAd={"sections":{"jobDescription":{"text":"Finance and accounting"},
               "qualifications":{"text":"Qualifications: Chartered Accountant required"}}})
    r.update(kw)
    return r

class SmartRecruitersTests(unittest.TestCase):
    def test_current_verified_role(self):
        j=normalise(row(),detail(),BOARD,NOW)
        self.assertIsNotNone(j)
        self.assertTrue(j["ca_required"])
        self.assertTrue(verified_job(j,{"smartrecruiters_employers":[BOARD]},NOW))
        self.assertFalse(verified_job(j,{},NOW))
    def test_invalid_details(self):
        for d in [detail(active=False),detail(id="999"),detail(releasedDate="2026-12-14T12:00:00Z"),detail(releasedDate=None),
                  detail(postingUrl="https://jobs.smartrecruiters.com.fake.example/WNSGlobalServices144/123456"),
                  detail(postingUrl="https://jobs.smartrecruiters.com/Other/123456"),
                  detail(location={"country":"US","city":"Kochi"}),
                  detail(name="Unrelated vacancy"),detail(jobAd={})]:
            self.assertIsNone(normalise(row(),d,BOARD,NOW),d)
    def test_index_age(self):
        self.assertFalse(valid_index(row(releasedDate="2026-12-01T12:00:00Z"),BOARD,NOW))
        self.assertFalse(valid_index(row(releasedDate=None),BOARD,NOW))
    def test_public_only_host_id(self):
        self.assertTrue(posting_url(URL,BOARD["slug"],"123456"))
        self.assertFalse(posting_url(URL,BOARD["slug"],"999"))
