import datetime as dt
import json
import unittest

from scripts.barclays_india_preview import Board, parse_detail, preview, FINANCE_INDEX, detail_result
from unittest.mock import patch

URL = "https://search.jobs.barclays/job/noida/treasury-analyst/13015/12345"
CARD = {"url": URL, "title": "Treasury Analyst", "location": "Noida, India", "date": "18 Dec"}
NOW = dt.datetime(2026, 12, 19, tzinfo=dt.timezone.utc)
TARGET = "https://barclays.wd3.myworkdayjobs.com/External_Career_Site_Barclays/job/Noida/Treasury-Analyst_JR-121/apply"
ROW = {"@type": "JobPosting", "title": CARD["title"], "url": URL,
       "datePosted": "2026-12-18", "hiringOrganization": {"name": "Barclays"},
       "jobLocation": {"address": {"addressCountry": "IN", "addressLocality": "Noida"}},
       "description": "<p>Degree in Finance or Accounting required.</p>",
       "identifier": {"value": "JR-121"}}

def markup(row=ROW, extra="", target=TARGET):
    return ('<script type="application/ld+json">' + json.dumps(row) +
            '</script><a data-selector-name="job-apply-link" data-job-id="12345" ' +
            extra + f' href="{target}">Apply for job</a>')


class BarclaysPreviewTests(unittest.TestCase):
    def test_requires_search_results_membership_and_matching_job_id(self):
        content = ('<div class="list-item--card"><a class="job-title--link" href="/job/noida/other/13015/765" data-job-id="765">Other</a></div>'
                   '<section id="search-results-list"><div class="list-item--card"><a class="job-title--link" href="' + URL +
                   '" data-job-id="12345"><strong>Treasury Analyst</strong></a><div class="job-location">Noida, India</div>'
                   '<div class="job-date"><img src="date" /><span>18 Dec</span></div></div></section>')
        parser = Board()
        parser.feed(content)
        self.assertEqual(parser.rows, [CARD])

    def test_live_shape_extracts_exact_original_date_and_requisition(self):
        result = parse_detail(CARD, markup(), NOW)
        self.assertEqual(result["requisition_id"], "JR-121")
        self.assertEqual(result["date"], "2026-12-18")
        self.assertEqual(result["company"], "Barclays")

    def test_rejects_stale_closed_wrong_company_or_wrong_id(self):
        for row in (dict(ROW, datePosted="2026-11-25"), dict(ROW, status="Closed"),
                    dict(ROW, hiringOrganization={"name": "Fake Barclays"}),
                    dict(ROW, url=URL.replace("12345", "22222"))):
            with self.subTest(row=row):
                self.assertIsNone(parse_detail(CARD, markup(row), NOW))

    def test_rejects_disabled_mismatched_or_foreign_apply(self):
        self.assertIsNone(parse_detail(CARD, markup(extra='aria-disabled="true"'), NOW))
        self.assertIsNone(parse_detail(CARD, markup(target=TARGET.replace("JR-121", "JR-212")), NOW))
        self.assertIsNone(parse_detail(CARD, markup(target=TARGET.replace("barclays.wd3.myworkdayjobs.com", "example.com")), NOW))

    def test_localized_detail_alias_is_same_requisition(self):
        alias = URL.replace("/job/", "/en/job/")
        card = dict(CARD, url=alias)
        result, reason = detail_result(card, markup(), NOW)
        self.assertEqual(reason, "verified")
        self.assertEqual(result["link"], alias)

    def test_finance_category_is_separate_authorized_index(self):
        content = ('<section id="search-results-list"><div class="list-item--card"><a class="job-title--link" href="' + URL +
                   '" data-job-id="12345">Treasury Analyst</a><div class="job-location">Noida, India</div>'
                   '<div class="job-date">18 Dec</div></div></section>')
        responses = ["User-agent: *\nDisallow:", content, markup()]
        with patch("scripts.barclays_india_preview.fetch", side_effect=responses) as fetch:
            with patch("scripts.barclays_india_preview.time.sleep"):
                result = preview(NOW, 1, 1, finance=True)
        self.assertEqual(fetch.call_args_list[1].args[0], FINANCE_INDEX)
        self.assertEqual(len(result["jobs"]), 1)

    def test_robots_denial_stops_before_board(self):
        with patch("scripts.barclays_india_preview.fetch", return_value="User-agent: *\nDisallow: /search-jobs/") as mocked:
            with self.assertRaisesRegex(RuntimeError, "robots_disallowed"):
                preview(NOW, 1, 1)
        self.assertTrue(mocked.call_args.args[0].endswith("/robots.txt"))
        mocked.assert_called_once()
