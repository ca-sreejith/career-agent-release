import datetime as dt
import unittest
from scripts.lever_jobs import normalise
from scripts.publish_jobs import job_tags

NOW = dt.datetime(2026,12,15,12,tzinfo=dt.timezone.utc)
BOARD = {"slug":"Sprinto","company":"Sprinto"}

def fixture(**changes):
    row = dict(text="Analyst", categories={"location":"Kochi, India","department":"Finance","commitment":"Full-time"},
               hostedUrl="https://jobs.lever.co/sprinto/example",descriptionPlain="B.Com preferred",workplaceType="on-site",createdAt=int((NOW-dt.timedelta(days=1)).timestamp()*1000))
    row.update(changes)
    return row

class ClassificationTests(unittest.TestCase):
    def test_department_match(self):
        job = normalise(fixture(),BOARD,NOW)
        self.assertIsNotNone(job)
        self.assertIn("#FinanceJobs",job_tags(job))
        self.assertIn("#KeralaJobs",job_tags(job))
    def test_generic_outside_finance(self):
        self.assertIsNone(normalise(fixture(categories={"location":"Kochi, India","department":"Engineering"},descriptionPlain="Engineering experience required"),BOARD,NOW))
    def test_technical_role(self):
        self.assertIsNone(normalise(fixture(text="Software Engineer - Finance",descriptionPlain="B.Tech required"),BOARD,NOW))
        self.assertIsNotNone(normalise(fixture(text="Software Engineer - Finance",descriptionPlain="Qualifications: B.Com accepted"),BOARD,NOW))
    def test_internship(self):
        job = normalise(fixture(text="Finance Intern"),BOARD,NOW)
        self.assertIn("#Internship",job_tags(job))
    def test_industrial_training(self):
        job = normalise(fixture(text="Finance Trainee (CA Industrial Training)"),BOARD,NOW)
        self.assertIn("#IndustrialTraining",job_tags(job))
    def test_no_qualification_tag_inference(self):
        job = normalise(fixture(),BOARD,NOW)
        self.assertNotIn("#BCom",job_tags(job))
