import datetime as dt
import unittest
from scripts.professional_firms_preview import extract, extract_nexdigm

PAGE="https://careers.ey.com/ey/search/"
TODAY=dt.date(2026,12,15)

def row(title,loc,date="",href="/ey/job/Finance/1234/"):
    return f'<tr><td><a href="{href}">{title}</a></td><td>{loc}</td><td>{date}</td></tr>'

class ProfessionalFirmTests(unittest.TestCase):
    def test_india_and_link(self):
        result=extract(row("Tax Associate","Kochi, KL, IN, 682313"),PAGE,"EY",TODAY)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["url"],"https://careers.ey.com/ey/job/Finance/1234/")
        self.assertEqual(result[0]["date_label"],"Unknown")
        self.assertIsNone(result[0]["date"])
        self.assertEqual(result[0]["status"],"candidate_only")
    def test_foreign(self):
        self.assertEqual(extract(row("Tax Associate","London, GB"),PAGE,"EY",TODAY),[])
    def test_stale(self):
        self.assertEqual(extract(row("Tax Associate","Kochi, India","Nov 1, 2026"),PAGE,"EY",TODAY),[])
    def test_wrong_host(self):
        self.assertEqual(extract(row("Tax Associate","Kochi, India",href="https://other.example/job/Finance/1234/"),PAGE,"EY",TODAY),[])
    def test_technical(self):
        self.assertEqual(extract(row("Software Engineer - Finance","Kochi, India"),PAGE,"EY",TODAY),[])
    def test_not_job(self):
        self.assertEqual(extract(row("Tax Associate","Kochi, India",href="/careers/"),PAGE,"EY",TODAY),[])
    def test_duplicate(self):
        item=row("Tax Associate","Kochi, India")
        self.assertEqual(len(extract(item+item,PAGE,"EY",TODAY)),1)

    def test_nexdigm_index_candidate(self):
        body='<a href="/career-details?id=a6a6adfbcaf104">Executive - Valuations</a><a href="https://bad.example/career-details?id=abcdef">Tax Manager</a>'
        jobs=extract_nexdigm(body,"https://www.nexdigm.com/careers/current-openings/","Nexdigm",TODAY)
        self.assertEqual(len(jobs),1)
        self.assertEqual(jobs[0]["status"],"candidate_only")
        self.assertEqual(jobs[0]["location"],"Not verified")
