import datetime as dt
import json
import unittest
from scripts.structured_jobs import extract,naukri_preview
from scripts.official_careers import valid_detail,permitted
from scripts.professional_firms_preview import extract as index_rows
from scripts.source_verification import verified_job

NOW=dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
EY="https://careers.ey.com/ey/job/Kochi-Finance-Analyst/123/"
NAUKRI="https://www.naukri.com/job-listings-finance-analyst-example-kochi-123"
def job(**kw):
    row={"@type":"JobPosting","title":"Finance Analyst","url":EY,
         "hiringOrganization":{"name":"EY"},
         "jobLocation":{"address":{"addressCountry":"IN","addressLocality":"Kochi"}},
         "datePosted":"2026-12-14","description":"<p>Qualifications: Chartered Accountant required</p>"}
    row.update(kw)
    return row
def html(row):
    return '<script type="application/ld+json">'+json.dumps({"@graph":[row]})+"</script>"
def candidate(**kw):
    row={"title":"Finance Analyst","date":"2026-12-14","url":EY}
    row.update(kw)
    return row

class StructuredJobsTests(unittest.TestCase):
    def test_graph_extraction(self):
        self.assertEqual(extract(html(job()))[0]["datePosted"],"2026-12-14")
    def test_naukri_preview_only(self):
        records=naukri_preview(html(job(url=NAUKRI,hiringOrganization={"name":"Example"})),NAUKRI,NOW)
        self.assertEqual(len(records),1)
        self.assertFalse(verified_job(records[0],{},NOW))
    def test_official_detail(self):
        j=valid_detail(candidate(),html(job()),"ey",NOW)
        self.assertTrue(j["ca_required"])
        cfg={"official_employers":[{"id":"ey","approved_for_publishing":True}]}
        self.assertTrue(verified_job(j,cfg,NOW))
        self.assertFalse(verified_job(j,{},NOW))
    def test_mismatch_missing_stale_and_foreign(self):
        for row in [job(datePosted=None),job(datePosted="2026-12-13"),job(validThrough="2026-12-13"),
                    job(title="Other role"),job(url="https://fake.example/job/123"),
                    job(hiringOrganization={"name":"Other"}),job(jobLocation={"address":{"addressCountry":"US","addressLocality":"New York"}})]:
            self.assertIsNone(valid_detail(candidate(),html(row),"ey",NOW),row)
        self.assertIsNone(valid_detail(candidate(url="https://careers.ey.com.fake.example/ey/job/Kochi-Finance-Analyst/123/"),html(job()),"ey",NOW))
    def test_robots(self):
        self.assertFalse(permitted("User-agent: *\nDisallow: /ey/job/",EY))
        self.assertFalse(permitted("User-agent: *\nDisallow: /*/job/*",EY))
        self.assertTrue(permitted("User-agent: *\nDisallow: /private/",EY))

    def test_ey_undated_index_requires_detail_date(self):
        markup='<table><tr><td><a href="/ey/job/Kochi-Finance-Analyst/123/">Finance Analyst</a></td><td>Kochi, KL, IN, 682313</td></tr></table>'
        candidates=index_rows(markup,"https://careers.ey.com/ey/search/","EY",NOW.date())
        self.assertEqual(len(candidates),1)
        self.assertIsNone(candidates[0]["date"])
        self.assertIsNotNone(valid_detail(candidates[0],html(job()),"ey",NOW))
        self.assertIsNone(valid_detail(candidates[0],html(job(datePosted=None)),"ey",NOW))

    def test_sap_microdata_fallback(self):
        markup='<div itemscope itemtype="https://schema.org/JobPosting"><meta itemprop="datePosted" content="2026-12-14"><span itemprop="title">Finance Analyst</span><meta itemprop="addressCountry" content="IN"><meta itemprop="addressLocality" content="Kochi"><span itemprop="hiringOrganization">EY</span><div itemprop="description"><p>Qualification</p><ul><li>Chartered Accountant (CA)</li></ul></div></div>'
        j=valid_detail(candidate(),markup,"ey",NOW)
        self.assertIsNotNone(j)
        self.assertTrue(j["ca_required"])
        self.assertIsNone(valid_detail(candidate(),markup.replace("2026-12-14","2026-12-01"),"ey",NOW))
        self.assertIsNone(valid_detail(candidate(),markup.replace("content=\"IN\"","content=\"US\""),"ey",NOW))

    def test_ey_actual_utc_date_format(self):
        markup='<div itemscope itemtype="https://schema.org/JobPosting"><meta itemprop="datePosted" content="Mon Dec 14 00:00:00 UTC 2026"><meta itemprop="validThrough" content="Wed Jun 30 18:30:00 UTC 2027"><span itemprop="title">Finance Analyst</span><meta itemprop="addressCountry" content="IN"><meta itemprop="addressLocality" content="Kochi"><span itemprop="hiringOrganization">EY</span><div itemprop="description"><p>Qualification</p><li>Chartered Accountant (CA)</li></div></div>'
        j=valid_detail(candidate(),markup,"ey",NOW)
        self.assertIsNotNone(j)
        self.assertEqual(j["date"],"2026-12-14")
        self.assertTrue(j["ca_required"])
        self.assertIsNone(valid_detail(candidate(),markup.replace("Wed Jun 30 18:30:00 UTC 2027","Sun Dec 13 00:00:00 UTC 2026"),"ey",NOW))

    def test_deloitte_street_address_matches_index(self):
        page="https://southasiacareers.deloitte.com/job/Chennai-Finance-Analyst/123/"
        row={"title":"Finance Analyst","url":page,"date":"2026-12-14","location":"Chennai, IN"}
        markup='<div itemscope itemtype="http://schema.org/JobPosting"><meta itemprop="datePosted" content="Mon Dec 14 02:00:00 UTC 2026"><meta itemprop="validThrough" content="Fri Dec 25 18:30:00 UTC 2026"><meta itemprop="streetAddress" content="Chennai, IN"><meta itemprop="hiringOrganization" content="deloitte"><span itemprop="title">Finance Analyst</span><span itemprop="description"><p>Key skills required:</p><li>CA</li></span></div>'
        self.assertTrue(valid_detail(row,markup,"deloitte",NOW)["ca_required"])
        self.assertIsNone(valid_detail(row,markup.replace("Chennai, IN","London, UK"),"deloitte",NOW))
        self.assertIsNone(valid_detail({**row,"location":"Mumbai, IN"},markup,"deloitte",NOW))
