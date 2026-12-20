import copy
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import employer_expansion as expansion, source_verification, quality_control

NOW = dt.datetime(2026,12,20,12,tzinfo=dt.timezone.utc)
CFG = json.loads(Path("config/sources.json").read_text())
BOARD = next(b for b in CFG["expansion_employers"] if b["id"]=="exl_india")
PORTAL = BOARD["portals"][0]
LINK = "https://fa-ewjt-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_2/job/123456"
TITLE = "Finance Analyst"


def row(**overrides):
    data={"@type":"JobPosting","title":TITLE,"url":LINK,"datePosted":"2026-12-19",
          "validThrough":"2027-01-01","hiringOrganization":{"name":"EXL"},
          "jobLocation":{"address":{"addressCountry":"IN","addressLocality":"Noida"}},
          "description":"<h2>Qualifications</h2><p>Chartered Accountant required</p><p>2 years of experience</p>"}
    data.update(overrides)
    return data


def markup(j):
    return '<script type="application/ld+json">'+json.dumps(j)+'</script>'


def parse(j,apply=True,visible=TITLE):
    return expansion.detail_result(BOARD,PORTAL,LINK,TITLE,markup(j),visible,NOW,apply)


class ExpansionTests(unittest.TestCase):
    def test_all_ten_enabled_pilot_only(self):
        selected=expansion.boards(CFG)
        self.assertEqual(set(selected),expansion.IDS)
        self.assertTrue(all(not b["approved_for_publishing"] for b in selected.values()))
        self.assertTrue(all(b["portals"] for b in selected.values()))

    def test_exact_registered_paths(self):
        routes={
            "bdo_india":"https://www.bdo.in/en-gb/careers/new-job-openings/tax-analyst",
            "grant_thornton_bharat":"https://www.grantthornton.in/careers/jobs/tax-analyst",
            "forvis_mazars_india":"https://careers-asia.forvismazars.com/job-offer/audit-analyst/",
            "rsm_india":"https://jobs.rsmus.com/job/tax-analyst",
            "nexdigm":"https://www.nexdigm.com/careers/career-details/?id=a69cb5a776aba7",
            "nangia_nxt":"https://nangianxt.com/careers/tax-analyst/",
            "exl_india":LINK,
            "genpact_india":"https://genpact.wd108.myworkdayjobs.com/en-US/External_Careers/job/India/Finance-Analyst_R12345",
            "jpmorgan_india":"https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/1234",
            "goldman_sachs_india":"https://higher.gs.com/roles/187231",
        }
        for name,b in expansion.boards(CFG).items():
            with self.subTest(name=name):
                self.assertTrue(any(expansion.detail_url(p,routes[name])==routes[name] for p in b["portals"]))

    def test_host_site_and_credential_rejected(self):
        self.assertEqual(expansion.detail_url(PORTAL,LINK.replace("CX_2","CX_3")),"")
        self.assertEqual(expansion.detail_url(PORTAL,LINK.replace("https://","https://evil.example@")),"")
        self.assertEqual(expansion.detail_url(PORTAL,LINK.replace("fa-ewjt-saasfaprod1.fa.ocs.oraclecloud.com","evil.example")),"")

    def test_index_only_descriptive_direct_job_links(self):
        pg=f'<a href="{LINK}?utm_campaign=x">Finance Analyst</a><a href="https://evil.example/job/2">Finance</a><a href="{LINK}">Apply</a>'
        self.assertEqual(expansion.candidates(PORTAL,pg),{LINK:TITLE})

    def test_current_job_normalises_but_stays_withheld(self):
        job,reason=parse(row())
        self.assertEqual(reason,"verified")
        self.assertEqual(job["date"],"2026-12-19")
        self.assertFalse(source_verification.verified_job(job,CFG,NOW))
        approved=copy.deepcopy(CFG)
        next(b for b in approved["expansion_employers"] if b["id"]==BOARD["id"])["approved_for_publishing"]=True
        self.assertTrue(source_verification.verified_job(job,approved,NOW))
        self.assertEqual(quality_control.tier(job),"A")
        self.assertFalse(source_verification.verified_job(dict(job,application_action_verified=False),approved,NOW))

    def test_invalid_or_undated_or_wrong_organisation(self):
        for overrides in (
            {"datePosted":None},{"datePosted":"2026-12-01"},{"datePosted":"2026-12-21"},
            {"validThrough":"2026-12-18"},{"hiringOrganization":{"name":"Not EXL"}},
            {"jobLocation":{"address":{"addressCountry":"US","addressLocality":"Boston"}}},
            {"description":"No qualification listed"},{"url":LINK+"1"},{"title":"Unrelated job"},
            {"status":"closed"},
        ):
            with self.subTest(overrides=overrides):
                self.assertIsNone(parse(row(**overrides))[0])

    def test_missing_application_or_closed(self):
        self.assertIsNone(parse(row(),apply=False)[0])
        self.assertIsNone(parse(row(),visible="This job is no longer available")[0])

    def test_visible_detail_checks(self):
        text=TITLE+"\nLocation: Noida, India\nPosting Date: December 19, 2026\nQualifications:\nCA required\nApply now"
        j,_=expansion.detail_result(BOARD,PORTAL,LINK,TITLE,"",text,NOW,True)
        self.assertIsNotNone(j)
        self.assertIsNone(expansion.detail_result(BOARD,PORTAL,LINK,TITLE,"",text.replace("December 19, 2026","3 days ago"),NOW,True)[0])
        self.assertIsNone(expansion.detail_result(BOARD,PORTAL,LINK,TITLE,"",text.replace("Noida, India","London, UK"),NOW,True)[0])

    def test_expansion_pilot_artifact_counts_not_publish(self):
        job,_=parse(row())
        health={}
        data={"at":NOW.isoformat(),"reports":{BOARD["id"]:{"status":"sample_verified","matches":1,"jobs":[job]}}}
        with tempfile.TemporaryDirectory() as td,patch.object(expansion,"PATH",Path(td)/"sample.json"):
            expansion.PATH.write_text(json.dumps(data))
            self.assertEqual(expansion.collect(NOW,CFG,health),[])
            self.assertEqual(health[BOARD["id"]]["matches"],1)
            self.assertEqual(health[BOARD["id"]]["approval"],"pilot_only")
            self.assertEqual(len(health),10)
            self.assertEqual(expansion.collect(NOW+dt.timedelta(minutes=11),CFG,health),[])
            self.assertEqual(health[BOARD["id"]]["status"],"artifact_missing")

    def test_schedule_due_and_restricted_cooldown(self):
        self.assertTrue(expansion.due(CFG,{},NOW,"publish"))
        state={"source_polls":{"employer_expansion":NOW.isoformat()}}
        self.assertFalse(expansion.due(CFG,state,NOW,"publish"))
        self.assertTrue(expansion.due(CFG,state,NOW,"preview"))
        report=expansion.probe(BOARD,NOW,{"retry_after":(NOW+dt.timedelta(hours=1)).isoformat()})
        self.assertEqual(report["status"],"cooldown")
        self.assertEqual(report["jobs"],[])

if __name__=="__main__":
    unittest.main()
