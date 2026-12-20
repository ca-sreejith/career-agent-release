import unittest
from scripts.priority_jobs import ca_match, employer_match, employer_tags, select_private, load_registry, private_match_reason
from scripts.publish_jobs import private_ca_digest, deliver_private_ca, select_public
from unittest.mock import patch
import datetime as dt

REGISTRY = load_registry()
def job(key="one",title="Financial Analyst",company="Example Co",qualifications=None,**kw):
    return dict(key=key,title=title,company=company,qualifications=qualifications or [],geo="Kochi, India",level="Junior",ca_required="CA" in (qualifications or []),
                link="https://example.com/job/"+key,date="2026-12-15",**kw)

class PriorityTests(unittest.TestCase):
    def test_aliases(self):
        for company,expected in [("Deloitte Haskins & Sells LLP","deloitte"),("B S R & Co. LLP","kpmg"),("S.R. Batliboi & Co. LLP","ey"),("PwC SDC","pwc"),("Mazars India","forvis_mazars"),("BPCL","bpcl")]:
            self.assertEqual(employer_match(company,REGISTRY)["id"],expected)
        self.assertNotEqual(employer_match("Lodha Developers",REGISTRY)["id"],employer_match("Lodha & Co.",REGISTRY)["id"])
    def test_explicit_ca(self):
        for title in ["Semi-Qualified CA","CA Finalist","Chartered Accountant","CA Fresher","Newly Qualified CA"]:
            self.assertTrue(ca_match(job(title=title)))
        self.assertTrue(ca_match(job(qualifications=["CA"])))
    def test_not_ca(self):
        self.assertFalse(ca_match(job(title="Audit Associate")))
        self.assertFalse(ca_match(job(title="California Analyst")))
        self.assertFalse(ca_match(job(title="CA Industrial Training",qualifications=["CA"])))
        self.assertFalse(ca_match(job(title="Software Engineer",qualifications=["CA"])))
    def test_private_dedup_and_priority(self):
        a=job("a",qualifications=["CA"],company="Deloitte USI")
        b=job("b",qualifications=["CA"])
        self.assertEqual([j["key"] for j in select_private([b,a,a],{},REGISTRY)],["a","b"])
        self.assertEqual([j["key"] for j in select_private([b,a],{"a":{"status":"sent"}},REGISTRY)],["b"])
    def test_tags(self):
        self.assertIn("#Big4",employer_tags(job(company="EY GDS"),REGISTRY))
        self.assertIn("#PSUJobs",employer_tags(job(company="IOCL"),REGISTRY))
    def test_digest_bound(self):
        message, included=private_ca_digest([job(str(i),title="x"*200,qualifications=["CA"]) for i in range(20)])
        self.assertLessEqual(len(message.encode("utf-16-le"))//2,3600)
        self.assertTrue(included)
        self.assertIn("Apply / full eligibility:",message)
    @patch("scripts.publish_jobs.save")
    @patch("scripts.publish_jobs.telegram")
    def test_private_delivery_independent_of_public_record(self,send,save):
        j=job(qualifications=["CA"])
        state={"jobs":{"one":{"status":"sent"}}}
        now=dt.datetime(2026,12,15,tzinfo=dt.timezone.utc)
        deliver_private_ca("123",[j],state,now)
        self.assertEqual(state["private_ca_jobs"]["one"]["status"],"sent")
        self.assertEqual(send.call_args.args[0],"123")
        deliver_private_ca("123",[j],state,now)
        self.assertEqual(send.call_count,1)
    @patch("scripts.publish_jobs.save")
    @patch("scripts.publish_jobs.telegram",side_effect=RuntimeError("uncertain"))
    def test_private_uncertain_no_retry(self,send,save):
        j=job(qualifications=["CA"])
        state={}
        now=dt.datetime(2026,12,15,tzinfo=dt.timezone.utc)
        deliver_private_ca("123",[j],state,now)
        self.assertEqual(state["private_ca_jobs"]["one"]["status"],"pending")
        deliver_private_ca("123",[j],state,now)
        self.assertEqual(send.call_count,1)

    def test_master_watchlist_categories_and_priority(self):
        for name in ["CRISIL","McKinsey & Company","Federal Bank","Cochin Shipyard","Tata Motors","POWERGRID","SBI","Varma & Varma","KSEB","Goldman Sachs"]:
            self.assertIsNotNone(employer_match(name,REGISTRY), name)
        self.assertTrue(employer_match("Federal Bank",REGISTRY)["kerala_watchlist"])
        self.assertEqual(employer_match("Deloitte USI",REGISTRY)["priority_tier"],1)
        self.assertEqual(employer_match("CRISIL",REGISTRY)["priority_tier"],2)
        self.assertEqual(employer_match("POWERGRID",REGISTRY)["priority_tier"],3)
        self.assertEqual(employer_match("Goldman Sachs",REGISTRY)["priority_tier"],4)

    def test_general_finance_goes_to_public_only(self):
        j=job(title="Product Control Analyst",company="UBS")
        self.assertFalse(ca_match(j))
        self.assertFalse(private_match_reason(j,REGISTRY))
        self.assertEqual(select_private([j],{},REGISTRY),[])
        self.assertEqual(private_ca_digest([j])[1],[])
        self.assertEqual(select_public([j],{}),[j])

    def test_exclusions_and_explicit_priority(self):
        for title in ["SAP ERP Implementation Consultant","ERP Functional Consultant","CA Industrial Training","Software Engineer"]:
            self.assertFalse(private_match_reason(job(title=title,company="Deloitte",qualifications=["CA"]),REGISTRY))
        self.assertFalse(private_match_reason(job(title="Business Analyst",company="Deloitte"),REGISTRY))
        self.assertFalse(private_match_reason(job(title="Financial Analyst",company="Unknown Employer"),REGISTRY))
        explicit=job("a",qualifications=["CA"])
        potential=job("b",company="Deloitte")
        self.assertEqual([j["key"] for j in select_private([potential,explicit],{},REGISTRY)],["a"])
        self.assertEqual({j["key"] for j in select_public([potential,explicit],{})},{"a","b"})
        self.assertEqual(select_public([potential,explicit],{"a":{"status":"sent"}}),[potential])
