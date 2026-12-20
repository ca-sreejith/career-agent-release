import datetime as dt
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from scripts.crowe_india_preview import ATS, EMPLOYER, HOST, INDEX, index_rows, require_job, detail_result, run, sitemap_urls
from scripts.delivery_rules import IST

NOW = dt.datetime(2026, 12, 19, 22, tzinfo=IST)
URL = f"https://{HOST}/job/CROCROUSR123EXTERNALENUS/Internal-Audit-Senior"
APPLY = f"https://{ATS}/External_Careers/job/Noida-Uttar-Pradesh-India/Internal-Audit-Senior_R-123-1/apply"
CARD = dict(reqId="R-123", title="Internal Audit Senior", postedDate="2026-12-18T00:00:00+0000",
            companyName=EMPLOYER, country="India", siteType="external", applyUrl=APPLY)
JOB = {"@type": "JobPosting", "title": CARD["title"], "datePosted": "2026-12-18",
       "identifier": {"value": "R-123"}, "hiringOrganization": {"name": EMPLOYER},
       "jobLocation": {"address": {"addressCountry": "India", "addressLocality": "Noida"}},
       "description": "<p>Required: Chartered Accountant (CA).</p> Experience with statutory audit."}


def index(*cards):
    return "phApp.ddo = " + json.dumps({"eagerLoadRefineSearch":{"data":{"jobs":cards}}}) + ";"


def detail(job=JOB, apply=APPLY):
    return ('<script type="application/ld+json">' + json.dumps(job) + '</script>'
            + '<script>' + json.dumps({"applyUrl": apply}) + '</script>')


class CroweIndiaPreviewTests(unittest.TestCase):
    def test_exact_live_candidate(self):
        req, candidate = next(index_rows(index(CARD), NOW))
        job = require_job(candidate, req, URL, detail(), NOW)
        self.assertEqual(job["key"], "official:crowe_india:R-123")
        self.assertEqual(job["link"], URL)

    def test_stale_undated_foreign_or_unverified_card_rejected(self):
        for changes in ({"postedDate":"2026-11-18"}, {"postedDate":None}, {"country":"United States"},
                        {"companyName":"Other"}, {"applyUrl":"https://example.net/apply"},
                        {"applyUrl":APPLY.replace("R-123","R-321")}):
            with self.subTest(changes=changes):
                self.assertEqual(list(index_rows(index(dict(CARD, **changes)), NOW)), [])

    def test_expired_date_conflict_and_wrong_identity_rejected(self):
        req, candidate = next(index_rows(index(CARD), NOW))
        for changes in ({"datePosted":"2026-12-04"}, {"validThrough":"2026-12-18"},
                        {"identifier":{"value":"R-321"}}, {"active":False},
                        {"hiringOrganization":{"name":"Other"}}, {"title":"Unrelated Job"}):
            with self.subTest(changes=changes):
                self.assertIsNone(require_job(candidate, req, URL, detail(dict(JOB, **changes)), NOW))
        self.assertIsNone(require_job(candidate, req, URL, detail(apply=""), NOW))
        self.assertIsNone(require_job(candidate, req, URL, detail()+"Sorry, this job is no longer available", NOW))

    def test_rejected_detail_exposes_reason_and_filled_variants(self):
        req, candidate = next(index_rows(index(CARD), NOW))
        self.assertEqual(detail_result(candidate, req, URL, detail(apply=""), NOW)[1], "detail_apply_mismatch")
        self.assertEqual(detail_result(candidate, req, URL, detail()+"We're sorry… the job you are trying to apply for has been filled.", NOW)[1], "closed_visible")
        self.assertEqual(detail_result(candidate, req, URL, detail(dict(JOB, datePosted="2026-12-04")), NOW)[1], "detail_date_missing_or_outside_window")

    def test_both_recent_dates_choose_older_and_keep_evidence(self):
        req,candidate=next(index_rows(index(CARD),NOW))
        for detail_date,expected in [("2026-12-17","2026-12-17"),("2026-12-19","2026-12-18")]:
            job=require_job(candidate,req,URL,detail(dict(JOB,datePosted=detail_date)),NOW)
            self.assertEqual(job["date"],expected)
            self.assertEqual(job["source_index_date"],"2026-12-18")
            self.assertEqual(job["source_detail_date"],detail_date)
        for date in ("2026-12-01","2026-12-21",None):
            self.assertIsNone(require_job(candidate,req,URL,detail(dict(JOB,datePosted=date)),NOW))

    def test_script_only_closure_template_does_not_reject_open_job(self):
        req, candidate = next(index_rows(index(CARD), NOW))
        self.assertIsNotNone(require_job(candidate, req, URL, detail()+'<script>let text="Sorry, this job is no longer available";</script>', NOW))
        self.assertIsNotNone(require_job(candidate, req, URL, detail()+'<div hidden>Sorry, this job is no longer available</div>', NOW))

    def test_sitemap_never_uses_lastmod_or_foreign_details(self):
        sitemap = f"<urlset><url><loc>{URL}</loc><lastmod>2099-11-11</lastmod></url>" \
                  "<url><loc>https://other.invalid/job/R-123/Internal-Audit-Senior</loc></url></urlset>"
        self.assertEqual(list(sitemap_urls(sitemap)), [("R-123",URL)])
        with self.assertRaises(ValueError):
            list(sitemap_urls("<!DOCTYPE foo><urlset/>"))

    def test_preview_entry_point_reads_permitted_pages_once_and_deduplicates(self):
        responses = {
            f"https://{HOST}/robots.txt":"User-agent: *\nDisallow: */apply",
            f"https://{HOST}/sitemap.xml":f"<urlset><url><loc>{URL}</loc></url></urlset>",
            INDEX:index(CARD),
            INDEX+"?from=10&s=1":index(CARD),
            URL:detail(),
        }
        with patch("scripts.crowe_india_preview.fetch", side_effect=lambda url,*_:responses[url]) as fetch:
            with patch("scripts.crowe_india_preview.time.sleep"):
                result = run(NOW,pages=2)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],list(responses))
        self.assertEqual(result["status"], "preview_only")
        self.assertEqual(result["details_checked"],1)
        self.assertEqual(len(result["jobs"]),1)

    def test_bounded_timeout_retry_and_no_access_denial_workaround(self):
        robots = "User-agent: *\nDisallow: */apply"
        empty = "<urlset/>"
        with patch("scripts.crowe_india_preview.fetch", side_effect=[robots, URLError(TimeoutError()), empty, index()]) as fetch:
            with patch("scripts.crowe_india_preview.time.sleep"):
                self.assertEqual(run(NOW,pages=1)["jobs"], [])
        self.assertEqual(fetch.call_count,4)
        for status in (403,429):
            with patch("scripts.crowe_india_preview.fetch", side_effect=[robots, HTTPError(INDEX,status,"denied",None,None)]) as fetch:
                with patch("scripts.crowe_india_preview.time.sleep"):
                    with self.assertRaises(HTTPError):
                        run(NOW,pages=1)
            self.assertEqual(fetch.call_count,2)


if __name__ == "__main__":
    unittest.main()
