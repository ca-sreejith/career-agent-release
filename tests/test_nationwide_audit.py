import datetime as dt
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts import nationwide_audit as na, official_careers as oc
from scripts.source_verification import verified_job

NOW=dt.datetime(2026,12,19,4,tzinfo=dt.timezone.utc)
EY=dict(id="ey",index="https://careers.ey.com/ey/search/?q=&locationsearch=India")
RULES="User-agent: *\nAllow: /"

def page(number, total, first, last, *, dated=False, country="Kochi, IN +2 more…"):
    pages=(total+24)//25
    rows="".join(f'<tr><td><a href="/ey/job/Role/{i}/">Role</a></td><td>{country}</td>'
                 +("<td>Dec 18, 2026</td>" if dated else "")+"</tr>" for i in range(first,last+1))
    return f'<p>Results <b>{first}</b> – <b>{last}</b> of {total} Page {number} of {pages}</p><table>{rows}</table>'

class NationalAuditTests(unittest.TestCase):
    def audit(self, pages, **kw):
        with patch.object(oc,"fetch",side_effect=[RULES,*pages]),patch.object(na.time,"sleep"):
            return na.audit(EY,NOW,**kw)

    def test_census_only_after_unique_contiguous_pages(self):
        r=self.audit([page(1,26,1,25), page(2,26,26,26)])
        self.assertTrue(r["index_census_complete"])
        self.assertFalse(r["fresh_eligible_census_complete"])
        self.assertEqual(r["rows_seen"],26)
        self.assertEqual(r["unknown_date_rows"],26)
        self.assertEqual(r["visible_india_rows"],26)

    def test_budget_is_partial(self):
        r=self.audit([page(1,26,1,25,dated=True)],max_pages=1)
        self.assertFalse(r["index_census_complete"])
        self.assertEqual(r["fresh_dated_rows"],25)
        self.assertEqual(r["reason"],"page_budget")

    def test_repeated_page_not_complete(self):
        r=self.audit([page(1,26,1,25),page(1,26,1,25)])
        self.assertTrue(r["page_mismatch"])
        self.assertFalse(r["index_census_complete"])

    def test_totals_change(self):
        r=self.audit([page(1,26,1,25),page(2,27,26,27)])
        self.assertTrue(r["count_drift"])
        self.assertFalse(r["index_census_complete"])

    def test_country_only_when_offered(self):
        metadata=na.PageMetadata()
        metadata.feed('<select name="optionsFacetsDD_country"><option value="IND" selected>India</option></select>')
        self.assertEqual(metadata.india_option,"IND")
        self.assertTrue(metadata.india_selected)
        r=self.audit([page(1,1,1,1)])
        self.assertEqual(r["country_filter"],"not_observed")

    def test_disabled_usi_no_requests_or_delivery(self):
        cfg=json.loads(Path("config/sources.json").read_text())
        board=next(b for b in cfg["official_employers"] if b["id"]=="deloitte_usi")
        self.assertFalse(board["enabled"])
        job=dict(source="Official employer careers",source_board="deloitte_usi",company="Deloitte US-India Offices",
                 link="https://usijobs.deloitte.com/en_US/careersUSI/JobDetail/Test/123",date="2026-12-18",
                 posted_at="2026-12-18T10:00:00Z",date_label="Posted")
        with patch.object(oc,"fetch") as f,patch.object(na,"audit") as a:
            self.assertEqual(oc.collect(NOW,[board]),[])
            self.assertEqual(na.run([board],NOW,{}),[dict(employer="deloitte_usi",status="paused")])
            f.assert_not_called()
            a.assert_not_called()
        self.assertFalse(verified_job(job,{"official_employers":[dict(board,approved_for_publishing=True)]},NOW))

    def test_restricted_host_not_retried(self):
        with patch.object(na,"audit") as a:
            self.assertEqual(na.run([EY],NOW,{"ey":{"health":{"status":"restricted"}}})[0]["status"],
                             "skipped_after_collection_failure")
            a.assert_not_called()

if __name__=="__main__":
    unittest.main()
