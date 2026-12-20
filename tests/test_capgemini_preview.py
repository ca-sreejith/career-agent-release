import datetime as dt
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import capgemini_preview as cap

NOW = dt.datetime(2026, 12, 20, 10, tzinfo=dt.timezone.utc)
URL = cap.BASE + "/job/Kolkata-Associate-Accounts-Payable-Expert/1467084033/"
TITLE = "Associate Accounts Payable Expert"
INDEX = '<a href="' + URL + '?track=no">' + TITLE + '</a>'
CANDIDATE = {"url": URL, "id": "1467084033", "title": TITLE}


def detail(**changes):
    row = {"@type": "JobPosting", "title": TITLE, "url": URL,
           "datePosted": "2026-12-17", "hiringOrganization": {"name": "Capgemini"},
           "jobLocation": {"address": {"addressCountry": "IN", "addressLocality": "Kolkata"}},
           "description": "Qualifications: Chartered Accountant required"}
    row.update(changes)
    return '<script type="application/ld+json">' + json.dumps(row) + '</script><a href="' + URL + 'apply">Apply now</a>'


class CapgeminiPreviewTests(unittest.TestCase):
    def test_only_official_current_index_links_and_no_tracking(self):
        html = INDEX + INDEX + INDEX.replace(cap.HOST, "invalid.example") + INDEX.replace("?track=no", "apply")
        self.assertEqual(cap.index_jobs(html, cap.index_for("accounting")), [CANDIDATE])

    def test_fresh_active_eligible_exact_detail_only(self):
        job, status = cap.verify(CANDIDATE, detail(), NOW)
        self.assertEqual(status, "verified")
        self.assertEqual(job["key"], "official:capgemini_india:1467084033")
        self.assertEqual(job["qualifications"], ["CA"])
        closed = detail() + "<p>Sorry, this position has been filled.</p>"
        self.assertEqual(cap.verify(CANDIDATE, closed, NOW), (None, "closed_or_filled"))
        invalid = [detail(datePosted="2026-12-04"), detail(validThrough="2026-12-18"), detail(datePosted=None),
                   detail(description="Role in finance"), detail(hiringOrganization={"name": "Other"}),
                   detail(url=URL.replace("1467084033", "1467084034")), detail().replace("Apply now", "Browse jobs"),
                   detail(jobLocation={"address": {"addressCountry": "US", "addressLocality": "Kolkata"}})]
        for markup in invalid:
            self.assertIsNone(cap.verify(CANDIDATE, markup, NOW)[0])

    def test_observe_exact_capgemini_talentcommunity_anchor_without_fetching(self):
        live = "https://careers.capgemini.com/job/Kolkata-Associate-Record-to-Analyze-Process-Expert/1467656733/"
        correct = '<a href="/talentcommunity/apply/1467656733/?locale=en_GB">Apply now »</a>'
        with patch.object(cap, "fetch") as fetch:
            self.assertTrue(cap.active_apply(live, correct))
            for invalid in (correct.replace("1467656733", "1467656734"),
                            correct.replace('href="/talentcommunity', 'href="https://other.example/talentcommunity'),
                            correct.replace("locale=en_GB", "locale=en_GB&locale=en_GB"),
                            correct.replace("Apply now", "Register now"),
                            correct.replace("apply/1467", "subscribe/1467")):
                self.assertFalse(cap.active_apply(live, invalid))
        fetch.assert_not_called()

    def test_disabled_apply_and_corporate_tax_search(self):
        self.assertFalse(cap.active_apply(URL, detail().replace("<a href=", '<a aria-disabled="true" href=')))
        self.assertIn("corporate+tax", cap.index_for("corporate tax"))
        self.assertTrue(cap.COMMERCE.search("Audit Senior"))

    def test_visible_sap_detail_fallback_requires_original_date_brand_and_location(self):
        visible = ('<h1>'+TITLE+'</h1><h2>Your profile</h2><p>Qualified Chartered Accountant required.</p>'
                   '<div>Ref. code: 123</div><div>Posted on: 17 Dec 2026</div>'
                   '<div>Brand: Capgemini</div><div>Location: Kolkata, IN</div>'
                   '<a href="'+URL+'apply">Apply now</a><script>let msg="this job is no longer available";</script>')
        job, reason = cap.verify(CANDIDATE, visible, NOW)
        self.assertEqual(reason, "verified")
        self.assertEqual(job["qualifications"], ["CA"])
        self.assertIsNone(cap.verify(CANDIDATE, visible.replace("Kolkata, IN","Kolkata, US"), NOW)[0])
        self.assertIsNone(cap.verify(CANDIDATE, visible.replace("17 Dec 2026","17 Nov 2026"), NOW)[0])

    def test_sitemap_uses_actual_member_and_never_lastmod_as_posted_date(self):
        xml = '<urlset><url><loc>'+URL+'</loc><lastmod>2026-12-20</lastmod></url></urlset>'
        kind, candidates = cap.sitemap_candidates(xml)
        self.assertEqual(kind,"urlset")
        self.assertEqual(candidates[0]["url"], URL)
        self.assertIsNone(cap.verify(candidates[0], detail(datePosted="2026-12-01"), NOW)[0])
        self.assertIsNotNone(cap.verify(candidates[0], detail(), NOW)[0])

    @patch.object(cap.time, "sleep")
    def test_production_rotates_sitemap_without_control_or_search(self, unused):
        url2=URL.replace("1467084033","1467084034")
        xml='<urlset><url><loc>'+URL+'</loc><lastmod>2026-12-20</lastmod></url><url><loc>'+url2+'</loc><lastmod>2026-12-19</lastmod></url></urlset>'
        with patch.object(cap,"fetch",side_effect=["User-agent: *\nDisallow:",xml,detail(url=url2).replace(URL,url2)]) as fetch:
            r=cap.run(NOW,"corporate tax",sitemap_only=True,sitemap_offset=1,sitemap_limit=1)
        self.assertEqual(r["sitemap_candidates"],2)
        self.assertEqual(r["sitemap_next_offset"],0)
        self.assertEqual(r["jobs"][0]["source_job_id"],"1467084034")
        self.assertEqual(fetch.call_args_list[1].args[0],cap.BASE+"/sitemap.xml")
        self.assertEqual(fetch.call_count,3)

    @patch.object(cap.time, "sleep")
    def test_control_never_enters_feed(self, unused):
        with patch.object(cap, "fetch", side_effect=["User-agent: *\nDisallow:", "", detail()]):
            result = cap.run(NOW, "corporate tax", control=(URL, TITLE))
        self.assertEqual(result["control"]["status"], "verified")
        self.assertEqual(result["jobs"], [])
        self.assertFalse(result["control"]["publish"])

    @patch.object(cap.time, "sleep")
    def test_robots_and_http_fail_closed(self, unused):
        disallow = "User-agent: *\nDisallow: /search/"
        with patch.object(cap, "fetch", return_value=disallow) as fetch:
            result = cap.run(NOW, "accounts payable")
        self.assertEqual(result["status"], "policy_or_http_failure")
        self.assertEqual(fetch.call_count, 1)
        denied = HTTPError(URL, 429, "limited", {}, None)
        with patch.object(cap, "fetch", side_effect=["User-agent: *\nDisallow:", INDEX, denied]) as fetch:
            result = cap.run(NOW, "accounts payable")
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(result["http"], 429)
        self.assertFalse(result["jobs"])
        self.assertFalse(result["window_verified"])
