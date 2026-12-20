import unittest
import datetime as dt
from scripts.greenhouse_jobs import normalise

NOW=dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
BOARD={"slug":"example","company":"Example"}
def row(**kw):
    return dict({"title":"Finance Analyst","location":{"name":"Bengaluru, India"},
                 "absolute_url":"https://job-boards.greenhouse.io/example/jobs/123",
                 "first_published":"2026-12-14T00:00:00Z",
                 "updated_at":"2026-12-15T00:00:00Z",
                 "content":"<p>Qualifications: Chartered Accountant required</p>"},**kw)

class GreenhouseTests(unittest.TestCase):
    def test_valid_and_required_ca(self):
        j=normalise(row(),BOARD,NOW)
        self.assertTrue(j["ca_required"])
        self.assertEqual(j["date"],"2026-12-14")
    def test_updated_date_not_original_date(self):
        self.assertIsNone(normalise(row(first_published="2026-12-01T00:00:00Z"),BOARD,NOW))
        self.assertIsNone(normalise(row(first_published=None),BOARD,NOW))
    def test_geography_and_link(self):
        self.assertIsNone(normalise(row(location={"name":"London, UK"}),BOARD,NOW))
        self.assertIsNone(normalise(row(absolute_url="https://job-boards.greenhouse.io/other/jobs/123"),BOARD,NOW))
    def test_optional_ca_public_only(self):
        j=normalise(row(content="<p>CA preferred; MBA or B.Com</p>"),BOARD,NOW)
        self.assertFalse(j["ca_required"])
