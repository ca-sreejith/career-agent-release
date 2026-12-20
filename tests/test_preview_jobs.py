import datetime as dt
import unittest
from scripts.preview_jobs import normalise

NOW = dt.datetime(2026, 12, 15, tzinfo=dt.timezone.utc)

def fixture(**changes):
    row = dict(title="Financial Analyst", companyName="Test Company",
               locationRestrictions=[{"alpha2":"IN"}], timezoneRestrictions=[],
               pubDate="2026-12-13T00:00:00Z", expiryDate="2026-12-30T00:00:00Z",
               applicationLink="https://himalayas.app/jobs/test", guid="fixture",
               description="MBA preferred; B.Com accepted", seniority=["Entry-level"],
               employmentType="Full Time")
    row.update(changes)
    return row

class FilterTests(unittest.TestCase):
    def test_india(self):
        j = normalise(fixture(), NOW)
        self.assertEqual(j["qualification_mentions"], ["B.Com", "MBA"])
    def test_worldwide(self):
        self.assertIsNotNone(normalise(fixture(locationRestrictions=[]), NOW))
    def test_us_only(self):
        self.assertIsNone(normalise(fixture(locationRestrictions=[{"alpha2":"US"}]), NOW))
    def test_timezone(self):
        self.assertIsNone(normalise(fixture(timezoneRestrictions=["-08:00"]), NOW))
    def test_missing_location(self):
        row = fixture()
        del row["locationRestrictions"]
        self.assertIsNone(normalise(row, NOW))
    def test_expired(self):
        self.assertIsNone(normalise(fixture(expiryDate="2026-12-14"), NOW))
    def test_stale(self):
        self.assertIsNone(normalise(fixture(pubDate="2026-11-01"), NOW))
    def test_noncommerce(self):
        self.assertIsNone(normalise(fixture(title="Software Engineer"), NOW))
    def test_fee(self):
        self.assertIsNone(normalise(fixture(description="Pay an application fee"), NOW))
    def test_link(self):
        self.assertIsNone(normalise(fixture(applicationLink="https://himalayas.app.fake.com"), NOW))
    def test_unknown_qualification(self):
        self.assertEqual(normalise(fixture(description="See listing"), NOW)["qualification_mentions"], [])
    def test_milliseconds(self):
        self.assertIsNotNone(normalise(fixture(pubDate=int((NOW-dt.timedelta(days=1)).timestamp()*1000)), NOW))
