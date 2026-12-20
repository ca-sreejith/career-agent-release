import datetime as dt
import json
import unittest
from unittest.mock import patch
from scripts import official_careers as oc, publish_jobs as pub

NOW = dt.datetime(2026, 12, 19, 4, tzinfo=dt.timezone.utc)
EY = dict(id="ey", index="https://careers.ey.com/ey/search/?locationsearch=India", approved_for_publishing=True, detail_limit=20)
D = dict(id="deloitte", index="https://southasiacareers.deloitte.com/go/test/123/")

def row(i):
    return dict(url=f"https://careers.ey.com/ey/job/Analyst/{i}/", title="Analyst", date=None)

class Progress(unittest.TestCase):
    def setUp(self):
        self.urls = []
        self.rows = [row(i) for i in range(24)]
        self.state = {}
        def fetch(url, host, deadline):
            self.urls.append(url)
            if host.startswith("south"):
                raise OSError()
            return "User-agent: *\nAllow: /"
        for name, method in [
            ("fetch", fetch), ("index_rows", lambda *a, **kw:self.rows),
            ("valid_detail", lambda r,*a:{"key":r["url"]})]:
            mock = patch.object(oc, name, side_effect=method)
            mock.start()
            self.addCleanup(mock.stop)
        sleep = patch.object(oc.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_resume(self):
        first = oc.collect(NOW, [EY], self.state)
        self.assertEqual(len(first), 20)
        self.assertEqual(self.state["ey"]["health"]["pending"], 4)
        state = json.loads(json.dumps(self.state))
        second = oc.collect(NOW+dt.timedelta(hours=2), [EY], state)
        self.assertEqual(len({x["key"] for x in first+second}), 24)
        self.assertTrue(any("startrow=50" in url for url in self.urls))

    def test_no_stale_delivery(self):
        oc.collect(NOW, [EY], self.state)
        self.rows = []
        self.urls.clear()
        self.assertEqual(oc.collect(NOW, [EY], self.state), [])
        self.assertFalse(any("/job/" in url for url in self.urls))

    def test_isolation(self):
        self.assertTrue(oc.collect(NOW, [D, EY], self.state))
        self.assertEqual(self.state["deloitte"]["health"]["status"], "error")
        self.assertEqual(oc.page_url(D["index"], "deloitte", 2), D["index"]+"50/")

class Details(unittest.TestCase):
    def test_matching_and_mismatched_details(self):
        for firm, name, link in [
            ("ey", "EY", row(1)["url"]),
            ("deloitte", "Deloitte", "https://southasiacareers.deloitte.com/job/Analyst/2/")]:
            candidate = dict(title="Tax Analyst", url=link, date="2026-12-18")
            obj = {"@type":"JobPosting", "datePosted":"2026-12-18", "title":"Tax Analyst",
                   "url":link, "hiringOrganization":{"name":name},
                   "jobLocation":{"address":{"addressCountry":"India","addressLocality":"Kochi"}},
                   "description":"Chartered Accountant required for tax audits and financial reporting."}
            def detail():
                return oc.valid_detail(candidate, '<script type="application/ld+json">'+json.dumps(obj)+'</script>', firm, NOW)
            self.assertTrue(detail())
            obj["title"] = "Other role"
            self.assertIsNone(detail())

class USI(unittest.TestCase):
    def test_production_path(self):
        from pathlib import Path
        from scripts.source_verification import verified_current_jobs
        cfg = json.loads(Path("config/sources.json").read_text())
        board = next(b for b in cfg["official_employers"] if b["id"] == "deloitte_usi")
        board.update(enabled=True, approved_for_publishing=True)
        cfg["official_employers"] = [board]
        url = "https://usijobs.deloitte.com/en_US/careersUSI/JobDetail/Tax-Analyst/123"
        obj = {"@type":"JobPosting", "datePosted":"2026-12-18", "title":"Tax Analyst",
               "url":url, "hiringOrganization":{"name":"Deloitte"},
               "jobLocation":{"address":{"addressCountry":"India","addressLocality":"Kochi"}},
               "description":"Chartered Accountant required for tax audits and financial reporting."}
        def fetch(link, host, deadline):
            if link.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /"
            if link == board["index"]:
                return f'<a href="{url}">Tax Analyst</a><a href="https://other.example/job">Tax Analyst</a>'
            self.assertEqual(link, url)
            return '<script type="application/ld+json">'+json.dumps(obj)+'</script>'
        with patch.object(oc, "fetch", side_effect=fetch), patch.object(oc.time, "sleep"):
            state = {}
            run = dict(pub.configured_sources("publish", cfg, state, NOW))["official_careers"]
            self.assertEqual(len(verified_current_jobs(run(NOW), cfg, NOW)), 1)
            for key, value in [("url",url+"9"), ("datePosted","2025-01-01"), ("title","Other"),
                               ("hiringOrganization", {"name":"Other Deloitte"}), ("jobLocation", {})]:
                with patch.dict(obj, {key:value}):
                    self.assertFalse(run(NOW))
            with patch.object(oc, "permitted", return_value=False):
                with self.assertRaises(RuntimeError):
                    run(NOW)
