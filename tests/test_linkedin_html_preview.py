import datetime as dt
import unittest
from scripts.linkedin_html_preview import parse_cards,preview

NOW=dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
def card(id="123",date="2026-12-14",title="Finance Analyst",loc="Kochi, India",host="www.linkedin.com"):
    return f'''<li><div class="base-card" data-entity-urn="urn:li:jobPosting:{id}">
    <a class="base-card__full-link" href="https://{host}/jobs/view/{id}/?trk=abc">View</a>
    <h3 class="base-search-card__title">{title}</h3>
    <h4 class="base-search-card__subtitle"><a>Example &amp; Co.</a></h4>
    <span class="job-search-card__location">{loc}</span>
    <time datetime="{date}">Yesterday</time></div></li>'''

class LinkedInHtmlTests(unittest.TestCase):
    def test_factual_fields(self):
        row=parse_cards(card())[0]
        self.assertEqual(row["company"].strip(),"Example & Co.")
        self.assertEqual(row["date_posted"],"2026-12-14")
        self.assertEqual(row["urn"],"urn:li:jobPosting:123")
    def test_duplicate_and_date_filter(self):
        r=preview(card()+card()+card("456",date="2026-12-07")+card("789",date=""),NOW)
        self.assertEqual(r["parsed_cards"],4)
        self.assertEqual(r["eligible_candidates"],1)
        self.assertFalse(r["records"][0]["ca_required"])
    def test_ca_title(self):
        r=preview(card(title="Chartered Accountant"),NOW)
        self.assertTrue(r["records"][0]["ca_required"])
    def test_foreign_and_host(self):
        self.assertEqual(preview(card(loc="London, UK")+card("456",host="bad.example"),NOW)["eligible_candidates"],0)
    def test_no_cards(self):
        self.assertEqual(preview("<html>Access unavailable</html>",NOW)["parsed_cards"],0)
