import datetime as dt
import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from scripts import official_careers as oc, publish_jobs as pub
from scripts.official_coverage_check import early_links, YELLO_BOARD, probe_early

NOW=dt.datetime(2026,12,19,6,tzinfo=dt.timezone.utc)
USI={"id":"deloitte_usi","index":"https://usijobs.deloitte.com/en_US/careersUSI/SearchJobs"}
EY={"id":"ey","index":"https://careers.ey.com/ey/search/?locationsearch=India","detail_limit":2}
RULES="User-agent: *\nAllow: /"


class Reliability(unittest.TestCase):
    def test_poll_boundary(self):
        cfg={"sources":[{"id":"official_careers","enabled":True,"publish":True,"interval_hours":2}]}
        state={"source_polls":{"official_careers":(NOW-dt.timedelta(hours=2)+dt.timedelta(seconds=2)).isoformat()}}
        self.assertIn("official_careers",dict(pub.configured_sources("publish",cfg,state,NOW)))
        self.assertFalse(pub.configured_sources("publish",cfg,{"source_polls":{"official_careers":NOW.isoformat()}},NOW))
        self.assertFalse(pub.configured_sources("publish",cfg,state,NOW-dt.timedelta(minutes=3)))

    def test_redirect_only_known_search(self):
        self.assertEqual(oc.index_redirect(USI["index"],"/careersusi","deloitte_usi"),"https://usijobs.deloitte.com/careersusi")
        for loc in ["https://other.test/careersusi","http://usijobs.deloitte.com/careersusi","/login","/careersusi?token=abc","/careersusi/JobDetail/A/1"]:
            self.assertIsNone(oc.index_redirect(USI["index"],loc,"deloitte_usi"))

    def test_redirect_rechecks_robots(self):
        calls=[]
        def fetch(url, host, deadline):
            calls.append(url)
            if url.endswith("robots.txt"):
                return "User-agent: *\nDisallow: /careersusi"
            raise HTTPError(url,301,"Moved",{"Location":"/careersusi"},io.BytesIO())
        state={}
        with patch.object(oc,"fetch",side_effect=fetch),patch.object(oc.time,"sleep"):
            with self.assertRaises(RuntimeError):
                oc.collect(NOW,[USI],state)
        self.assertNotIn("https://usijobs.deloitte.com/careersusi",calls)
        self.assertEqual(state["deloitte_usi"]["health"]["status"],"restricted")

    def test_429_cooldown_and_report(self):
        state={}
        def fetch(url,host,deadline):
            if url.endswith("robots.txt"): return RULES
            raise HTTPError(url,429,"Limited",{},io.BytesIO())
        with patch.object(oc,"fetch",side_effect=fetch) as f,patch.object(oc.time,"sleep"):
            with self.assertRaises(RuntimeError): oc.collect(NOW,[USI],state)
            initial=f.call_count
            with self.assertRaises(RuntimeError): oc.collect(NOW+dt.timedelta(hours=2),[USI],state)
            self.assertEqual(f.call_count,initial)
        self.assertEqual(state["deloitte_usi"]["health"]["status"],"restricted")

    def test_health_not_masked(self):
        state={"official_progress":{"ey":{"health":{"last_attempt":NOW.isoformat(),"status":"partial","matches":13}},
                                    "deloitte_usi":{"health":{"last_attempt":NOW.isoformat(),"status":"error","matches":0}}}}
        health=pub.official_health(state,NOW,{})
        self.assertEqual(health["status"],"partial")
        self.assertEqual(health["employers"]["deloitte_usi"],"error")
        self.assertEqual(len(pub.official_notices(state,NOW,{})),2)

    def test_no_artificial_page_cap(self):
        state={"ey":{"pages":{"0":40}}}
        row={"url":"https://careers.ey.com/ey/job/A/1/","title":"A","date":None}
        with patch.object(oc,"fetch",return_value=RULES+"\nPage 41 of 98"),patch.object(oc,"index_rows",return_value=[row]),patch.object(oc,"valid_detail",return_value={"key":"a"}),patch.object(oc.time,"sleep"):
            oc.collect(NOW,[EY],state)
        self.assertEqual(state["ey"]["pages"]["0"],41)

    def test_yello_preview_filters_non_board_links(self):
        valid=f"https://eyglobal.yello.co/jobs/abc?job_board_id={YELLO_BOARD}"
        markup=f'<a href="{valid}">One</a><a href="https://other.test/jobs/abc?job_board_id={YELLO_BOARD}">Bad</a><a href="/jobs/other?job_board_id=X">Bad</a>'
        self.assertEqual(early_links(markup),{valid:"One"})
        with patch.object(oc,"fetch",return_value="User-agent: *\nDisallow: /"),patch.object(oc.time,"sleep"):
            r=probe_early(NOW)
        self.assertEqual(r["status"],"restricted")
        self.assertFalse(r["publish"])

    def test_reconciliation(self):
        state={"official_progress":{"ey":{"ids":{"1":{"checked":"now","result":"verified","delivery_key":"a"},
                                                 "2":{"checked":"now","result":"not_verified_or_ineligible"},
                                                 "3":{}}}},
               "jobs":{"a":{"status":"sent"}},"private_ca_jobs":{"a":{"status":"sent"}},"vacancy_queue":{}}
        r=pub.reconcile_official(state)["ey"]
        self.assertEqual((r["observed"],r["checked"],r["unchecked"],r["verified"],r["public_sent"],r["private_sent"]),(3,2,1,1,1,1))
