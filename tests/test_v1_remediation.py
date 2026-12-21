import datetime as dt
import unittest
from unittest.mock import patch
from scripts.employer_qualifications import classify
from scripts.publish_jobs import grouped_public_batches, telegram_payload, telegram, TelegramRejected
from scripts import quality_control as qc
from scripts.delivery_rules import refresh_queue, reservation, delivery_done
from test_quality_control import official, CFG, NOW

class V1Remediation(unittest.TestCase):
    def test_conditions_and_ca_stage(self):
        def fields(s): return classify("Finance Analyst",s)["eligibility_requirements"]
        self.assertEqual([r["condition"] for r in fields("Qualifications: B.Com required; MBA preferred")],["required","preferred"])
        self.assertEqual(fields("Qualifications: B.Com and MBA required")[0]["condition"],"required_all")
        self.assertEqual(fields("Qualifications: B.Com or MBA required")[0]["condition"],"alternative")
        inter=classify("Finance Analyst","Qualifications: CA Inter required")
        self.assertEqual(inter["eligibility_requirements"][0]["credentials"],["CA Intermediate"])
        self.assertFalse(inter["ca_required"])
    def test_group_preserves_every_destination_and_requirement_conflicts(self):
        a,b=official(1),official(2)
        a.update(level="2 years of experience");b.update(level=a["level"])
        batches=grouped_public_batches([a,b],"More jobs: https://t.me/example")
        msg,links=telegram_payload(batches[0][0])
        self.assertEqual(msg.count("💼"),1)
        self.assertEqual(len(batches[0][1]),2)
        self.assertEqual({e["url"] for e in links if e["type"]=="text_link"},{a["link"],b["link"]})
        self.assertIn("2 requisitions",msg)
        b["eligibility_fingerprint"]="different"
        msg,_=telegram_payload(grouped_public_batches([a,b],"More jobs: https://t.me/example")[0][0])
        self.assertEqual(msg.count("💼"),2)
    def test_preferred_mba_does_not_allow_unrelated_technical_role(self):
        j=official(1)
        j.update(title="Software Developer",qualifications=["MBA"],eligibility_requirements=[{"condition":"preferred","credentials":["MBA"]}])
        self.assertFalse(qc.review([j],CFG,{},NOW)[0])
    def test_expiry_counter_and_uncertain_delivery_protection(self):
        j=official(1)
        state={"vacancy_queue":{j["key"]:j}}
        refresh_queue(state,[],NOW+dt.timedelta(days=8))
        self.assertEqual(state["delivery_metrics"]["expired_unpublished"],1)
        self.assertTrue(delivery_done(j,{j["key"]:reservation(j,NOW)}))
    @patch.dict("os.environ",{"TELEGRAM_BOT_TOKEN":"test"})
    @patch("scripts.publish_jobs.urlopen")
    def test_silent_delivery_returns_message_id(self,send):
        import io
        from urllib.parse import parse_qs
        send.return_value.__enter__.return_value=io.BytesIO(b'{"ok":true,"result":{"message_id":42}}')
        self.assertEqual(telegram("test","test",silent=True),42)
        self.assertEqual(parse_qs(send.call_args.args[0].data.decode())["disable_notification"],["true"])
    def test_public_catalog_exports_only_whitelisted_current_fields(self):
        from scripts.public_catalog import update_catalog, export_catalog
        import tempfile,json
        from pathlib import Path
        state={"jobs":{"secret":"private ledger"}}
        j=official(1);j["private_note"]="do not export"
        update_catalog(state,[j],CFG,NOW)
        self.assertEqual(len(state["public_catalog"]["jobs"]),1)
        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)/"jobs.json"
            export_catalog(state,dest,NOW)
            out=json.loads(dest.read_text())
            self.assertEqual(len(out["jobs"]),1)
            self.assertNotIn("private_note",str(out))
            self.assertNotIn("private ledger",str(out))
            export_catalog(state,dest,NOW+dt.timedelta(hours=25))
            self.assertEqual(json.loads(dest.read_text())["jobs"],[])
