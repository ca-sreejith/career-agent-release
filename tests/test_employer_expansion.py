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

    def test_goldman_pair_requires_same_id_title_live_date(self):
        b=expansion.boards(CFG)["goldman_sachs_india"]; p=b["portals"][0]
        link="https://higher.gs.com/roles/187231"
        ats="https://hdpc.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/LateralHiring/job/187231"
        self.assertEqual(expansion.public_pair(b,link,[ats+"/apply/email"]),ats)
        self.assertEqual(expansion.public_pair(b,link,[ats.replace("187231","187232")+"/apply/email"]),"")
        self.assertEqual(expansion.public_pair(b,link,[ats.replace("hdpc.fa.us2.oraclecloud.com","evil.example")+"/apply/email"]),"")
        title="Finance Analyst"
        body=title+"\nJob Identification\n187231\nLocations\nBengaluru, Karnataka, India\nPosting Date\n12/19/2026, 12:31 PM\nQualifications\nChartered Accountant required"
        pair=(ats,"",body,[title],True)
        args=(b,p,link,"Bengaluru Finance Analyst — Apply now","",title,NOW,True,[title])
        job,reason=expansion.detail_result(*args,pair)
        self.assertEqual(reason,"verified")
        self.assertEqual(job["evidence_url"],ats)
        self.assertEqual(job["date"],"2026-12-19")
        for bad in (None,(ats,"",body.replace("187231","187232"),[title],True),
                    (ats,"",body.replace("12/19/2026","12/01/2026"),[title],True),
                    (ats,"",body,[title],False),(ats,"",body.replace(title,"Tax Analyst"),["Tax Analyst"],True)):
            self.assertIsNone(expansion.detail_result(*args,bad)[0])

    def test_genpact_workday_bounded_date_and_qualification(self):
        from scripts.publish_jobs import posting_display
        b=expansion.boards(CFG)["genpact_india"]; p=b["portals"][0]
        link="https://genpact.wd108.myworkdayjobs.com/External_Careers/job/1401-G-India-Stellar-STPI-Noida/Associate---F-A---I2C-5A_JR10041783"
        title="Associate – F&A – I2C 5A"
        body=title+"\nApply\nlocations\n1401-G-India: Stellar, STPI, Noida\ntime type\nFull time\nposted on\nPosted Yesterday\ntime left to apply\nEnd Date: January 28, 2027 (30+ days left to apply)\njob requisition id\nJR10041783\nQualifications\nBachelors - Accounting, Bachelors - Commerce, Bachelors - Economics, Bachelors - Finance, Masters - Finance\nCertifications"
        def parse(text):
            return expansion.detail_result(b,p,link,title,"",text,NOW,True,[title])[0]
        job=parse(body)
        self.assertIsNotNone(job)
        self.assertEqual(job["date_window_days"],3)
        self.assertIn("Within 3 days",posting_display(job))
        self.assertTrue(expansion.verified_date_evidence(job,b,NOW))
        self.assertFalse(expansion.verified_date_evidence(dict(job,date_window_days=2),b,NOW))
        self.assertFalse(expansion.verified_date_evidence(job,b,NOW+dt.timedelta(days=5)))
        for old in ("Posted 7+ Days Ago","Posted 8 Days Ago","Recently"):
            self.assertIsNone(parse(body.replace("Posted Yesterday",old)))
        self.assertIsNone(parse(body.replace("JR10041783","JR99999999")))
        self.assertIsNone(parse(body.replace("1401-G-India: Stellar, STPI, Noida","London, UK")+"\nExperience with India"))
        self.assertIsNone(parse(body.replace("January 28, 2027","December 19, 2026")))
        self.assertTrue(expansion.same_listing(p,link,link.replace("/External_Careers","/en-US/External_Careers")))

    def test_rsm_observed_route_and_workday_pair(self):
        b=expansion.boards(CFG)["rsm_india"]; p=b["portals"][1]
        link="https://jobs.rsmus.com/posting/supervisor-canadian-national-tax-centre/JR122419"
        ats="https://rsm.wd1.myworkdayjobs.com/RSMCareers/job/Kolkata/Supervisor--Canadian-National-Tax-Centre_JR122419"
        title="Supervisor, Canadian National Tax Centre"
        self.assertEqual(expansion.detail_url(p,link),link)
        self.assertTrue(expansion.same_listing(p,link,link+"/"))
        self.assertEqual(expansion.public_pair(b,link,[ats+"/apply?source=RSM+Career+Site"]),ats)
        body=title+"\nLocations\nHyderabad\nKolkata\nTime Type\nFull time\nPosted on\nPosted 2 Days Ago\nJob Requisition ID\nJR122419\nRequired Qualifications\nBachelor’s degree in accounting, business, law, or a related field\nCPA license or equivalent"
        job,reason=expansion.detail_result(b,p,link,title,"",title,NOW,True,[title],(ats,"",body,[title],True))
        self.assertEqual(reason,"verified")
        self.assertIn("Hyderabad",job["geo"])
        self.assertTrue(expansion.verified_date_evidence(job,b,NOW))
        self.assertFalse(expansion.verified_date_evidence(dict(job,evidence_url=ats.replace("JR122419","JR122420")),b,NOW))

    def test_mazars_card_title_but_no_invented_date(self):
        b=expansion.boards(CFG)["forvis_mazars_india"]; p=b["portals"][0]
        link="https://careers-asia.forvismazars.com/job-offer/audit-analyst/"
        title="Executive – Audit and Assurance"
        body=title+"\nLocation\nGurugram, India\nQualification: UG – Preferably B.Com(H) PG – Chartered Accountant"
        args=(b,p,link,"Audit and Assurance Executive - Audit and Assurance Gurugram Apply now","")
        self.assertEqual(expansion.detail_result(*args,body,NOW,True,[title])[1],"posting_date_unverified")
        self.assertIsNotNone(expansion.detail_result(*args,body+"\nPosting Date: December 19, 2026",NOW,True,[title])[0])
        self.assertIsNone(expansion.detail_result(*args,body+"\nPosting Date: December 19, 2026",NOW,True,["Unrelated role"])[0])

    def test_immediate_repair_retry_without_unrelated_poll(self):
        state={"source_polls":{"employer_expansion":NOW.isoformat()},
               "adapter_health":{"employer_expansion":{i:{"status":"details_unverified"} for i in expansion.IDS}}}
        self.assertEqual(expansion.repair_due(CFG,state),expansion.REPAIRED)
        self.assertTrue(expansion.due(CFG,state,NOW,"publish"))
        for i in expansion.REPAIRED:
            state["adapter_health"]["employer_expansion"][i]["revision"]=expansion.REVISION
        self.assertFalse(expansion.due(CFG,state,NOW,"publish"))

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
