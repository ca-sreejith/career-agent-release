import datetime as dt
import unittest
from scripts.lever_jobs import normalise
from scripts.publish_jobs import configured_sources, format_job

NOW = dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
BOARD = {"slug":"paytm","company":"Paytm"}

def fixture(**changes):
    row = dict(text="Finance Analyst", categories={"location":"Bengaluru, India","commitment":"Full-time"},
               hostedUrl="https://jobs.lever.co/paytm/example",descriptionPlain="B.Com or MBA",workplaceType="on-site",createdAt=int((NOW-dt.timedelta(days=1)).timestamp()*1000))
    row.update(changes)
    return row

class SourceTests(unittest.TestCase):
    def test_lever(self):
        j = normalise(fixture(),BOARD,NOW)
        self.assertEqual(j["qualifications"],["B.Com","MBA"])
        self.assertIn("Date posted:",format_job(j))
        self.assertIsNone(normalise(fixture(createdAt=None),BOARD,NOW))
        self.assertIsNone(normalise(fixture(createdAt=int((NOW-dt.timedelta(days=8)).timestamp()*1000)),BOARD,NOW))
    def test_foreign(self):
        self.assertIsNone(normalise(fixture(categories={"location":"London, UK"}),BOARD,NOW))
    def test_url(self):
        self.assertIsNone(normalise(fixture(hostedUrl="https://jobs.lever.co/fake/example"),BOARD,NOW))
    def test_noncommerce(self):
        self.assertIsNone(normalise(fixture(text="Software Engineer",descriptionPlain="B.Tech required"),BOARD,NOW))
    def test_preview_vs_publish(self):
        cfg={"sources":[{"id":"lever","enabled":True,"publish":False,"interval_hours":6},
                        {"id":"jobicy","enabled":True,"publish":True,"interval_hours":1},
                        {"id":"jobspy","enabled":False,"publish":False,"interval_hours":24}]}
        self.assertEqual([x[0] for x in configured_sources("preview",cfg,{},NOW)],["lever","jobicy"])
        self.assertEqual([x[0] for x in configured_sources("publish",cfg,{},NOW)],["jobicy"])
    def test_cooldown(self):
        cfg={"sources":[{"id":"jobicy","enabled":True,"publish":True,"interval_hours":1}]}
        self.assertEqual(configured_sources("publish",cfg,{"last_poll":NOW.isoformat()},NOW),[])

    def test_preview_does_not_consume_public_cooldown(self):
        cfg={"sources":[{"id":"jobicy","enabled":True,"publish":True,"interval_hours":1}]}
        state={"preview_source_polls":{"jobicy":NOW.isoformat()}}
        self.assertEqual([x[0] for x in configured_sources("publish",cfg,state,NOW)],["jobicy"])
        self.assertEqual(configured_sources("preview",cfg,state,NOW),[])
    def test_public_poll_does_not_consume_preview_cooldown(self):
        cfg={"sources":[{"id":"jobicy","enabled":True,"publish":True,"interval_hours":1}]}
        state={"source_polls":{"jobicy":NOW.isoformat()}}
        self.assertEqual([x[0] for x in configured_sources("preview",cfg,state,NOW)],["jobicy"])
        self.assertEqual(configured_sources("publish",cfg,state,NOW),[])
