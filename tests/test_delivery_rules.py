import datetime as dt
import unittest
from scripts.delivery_rules import required_ca, fresh, refresh_queue, public_batches
from scripts.publish_jobs import MAX_POSTS, normalise, format_job
from scripts.priority_jobs import private_match_reason, load_registry

NOW=dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
class DeliveryRulesTests(unittest.TestCase):
    def test_required_not_mentioned_or_preferred(self):
        self.assertTrue(required_ca("Finance Analyst","Qualifications: Chartered Accountant"))
        self.assertTrue(required_ca("Finance Analyst","<li>Qualified CA mandatory</li>"))
        self.assertTrue(required_ca("Semi-qualified CA",""))
        for s in ["Work with chartered accountants","CA preferred","Qualifications: CA or MBA","CA not required","MBA required; CA would be a plus"]:
            self.assertFalse(required_ca("Finance Analyst",s),s)
    def test_dates(self):
        for row in [{"date":"2026-12-07"},{"date":"2026-12-16"},{"date":"2026-12-15","date_label":"Checked"},{"date":""},{"date":"2026-12-15","expires_at":"2026-12-14"}]:
            self.assertFalse(fresh(row,NOW),row)
        self.assertTrue(fresh({"date":"2026-12-08"},NOW))
        self.assertFalse(fresh({"date":"2026-12-08","posted_at":"2026-12-08T11:59:59Z"},NOW))
    def test_queue_keeps_unsent(self):
        state={}
        jobs=[{"key":str(i),"date":"2026-12-14","ca_required":i==1} for i in range(15)]
        self.assertEqual(len(refresh_queue(state,jobs,NOW)),15)
        state["jobs"]={"0":{"status":"sent"},"1":{"status":"sent"}}
        self.assertEqual(len(refresh_queue(state,[],NOW)),14)
        state["private_ca_jobs"]={"1":{"status":"sent"}}
        self.assertEqual(len(refresh_queue(state,[],NOW)),13)
        self.assertEqual(refresh_queue(state,[],NOW+dt.timedelta(days=8)),[])
    def test_batch_capacity(self):
        jobs=[{"key":str(i),"date":"2026-12-14"} for i in range(100)]
        batches=public_batches(jobs,lambda j:"x"*500)
        self.assertEqual(len(batches),5)
        self.assertGreater(sum(len(rows) for _,rows in batches),5)
        self.assertTrue(all(len(message.encode("utf-16-le"))//2<=3600 for message,_ in batches))
    def test_publication_cap_retains_overflow_without_duplicates(self):
        self.assertEqual(MAX_POSTS,15)
        state={}
        jobs=[{"key":str(i),"date":"2026-12-14"} for i in range(100)]
        refresh_queue(state,jobs,NOW)
        batches=public_batches(jobs,lambda job:"x"*800,limit=MAX_POSTS)
        self.assertEqual(len(batches),15)
        included=[job for _,rows in batches for job in rows]
        self.assertEqual(len(included),60)
        self.assertEqual([job["key"] for job in included],[str(i) for i in range(60)])
        state["jobs"]={job["key"]:{"status":"sent"} for job in included}
        remaining=refresh_queue(state,[],NOW)
        self.assertEqual([job["key"] for job in remaining],[str(i) for i in range(60,100)])
        self.assertEqual(len(public_batches(jobs[:2],lambda job:"x"*800,limit=MAX_POSTS)),1)
        self.assertTrue(all(len(message.encode("utf-16-le"))//2<=3600 for message,_ in batches))

    def test_jobicy_qualification_evidence(self):
        row={"jobTitle":"Finance Analyst","companyName":"Example","jobGeo":"India","pubDate":"2026-12-14T12:00:00Z","url":"https://jobicy.com/jobs/123"}
        j=normalise({**row,"jobDescription":"CA preferred"},NOW)
        self.assertFalse(private_match_reason(j,load_registry()))
        j=normalise({**row,"jobDescription":"Qualifications: Chartered Accountant required"},NOW)
        self.assertTrue(private_match_reason(j,load_registry()))
        self.assertIn("Date posted: 2026-12-14",format_job(j))
