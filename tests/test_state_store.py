import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts import state_store
from scripts.delivery_rules import public_batches

STATE = {"jobs": {"already_sent": {"status": "sent"}},
         "private_ca_jobs": {"private": {"status": "sent"}},
         "vacancy_queue": {"queued": {"key": "queued"}}}
A, B = "a"*40, "b"*40
ENV = {"CAREER_STATE_REPOSITORY": "example/private-data",
       "CAREER_STATE_REPOSITORY_ID": "12345",
       "CAREER_STATE_TOKEN": "test-placeholder",
       "GITHUB_REPOSITORY": "example/public-code", "MODE": "publish"}


class StateStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)/"state.json"
        self.sha = Path(self.tmp.name)/".sha"
        paths = patch.multiple(state_store, STATE=self.state, SHA=self.sha)
        paths.start()
        self.addCleanup(paths.stop)
        env = patch.dict("os.environ", ENV, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_private_restore_preserves_full_ledger(self):
        store = state_store.StateStore()
        with patch.object(store, "request", side_effect=[
            {"private": True, "id": 12345}, {"sha": A},
            {"encoding": "base64", "sha": A,
             "content": base64.b64encode(json.dumps(STATE).encode()).decode()}]):
            self.assertEqual(store.fetch(), STATE)
        self.assertEqual(state_store.read_local(), STATE)
        self.assertEqual(self.sha.read_text().strip(), A)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)

    def test_public_or_wrong_target_fails_closed(self):
        store = state_store.StateStore()
        for repo in ({"private": False, "id": 12345}, {"private": True, "id": 67890}):
            with patch.object(store, "request", return_value=repo) as request:
                with self.assertRaises(RuntimeError):
                    store.fetch()
                request.assert_called_once_with("")
        self.assertFalse(self.state.exists())

    def test_own_repository_rejected(self):
        with patch.dict("os.environ", {"GITHUB_REPOSITORY":"example/private-data"}):
            with self.assertRaises(RuntimeError):
                state_store.StateStore()

    def test_missing_state_or_token_fails_closed(self):
        with self.assertRaises(RuntimeError):
            state_store.read_local()
        with patch.dict("os.environ", {"CAREER_STATE_TOKEN":""}):
            with self.assertRaises(RuntimeError):
                state_store.StateStore()

    def test_write_uses_last_confirmed_sha_and_private_target(self):
        self.sha.write_text(A)
        store = state_store.StateStore()
        with patch.object(store, "request", side_effect=[
            {"private": True, "id": 12345}, {"content": {"sha": B}}]) as req:
            store.persist(STATE)
        self.assertEqual(req.call_args.kwargs["body"]["sha"], A)
        self.assertEqual(req.call_args.kwargs["body"]["author"], state_store.COMMIT_IDENTITY)
        self.assertEqual(req.call_args.kwargs["body"]["committer"], state_store.COMMIT_IDENTITY)
        self.assertTrue(state_store.COMMIT_IDENTITY["email"].endswith("@users.noreply.github.com"))
        self.assertEqual(json.loads(base64.b64decode(req.call_args.kwargs["body"]["content"])), STATE)
        self.assertEqual(self.sha.read_text().strip(), B)

    def test_conflict_does_not_advance_local_checkpoint(self):
        self.sha.write_text(A)
        store = state_store.StateStore()
        with patch.object(store, "request", side_effect=[
            {"private": True, "id": 12345}, RuntimeError("Conflict")]):
            with self.assertRaises(RuntimeError):
                store.persist(STATE)
        self.assertEqual(self.sha.read_text(), A)
        self.assertFalse(self.state.exists())

    def test_preview_never_writes_remote(self):
        with patch.dict("os.environ", {"MODE":"preview"}), patch.object(state_store.StateStore, "persist") as persist:
            state_store.save(STATE)
            persist.assert_not_called()
        self.assertEqual(json.loads(self.state.read_text()), STATE)

    def test_footer_budget_and_order(self):
        jobs = [{"key": str(i)} for i in range(10)]
        footer = "More verified commerce vacancies: https://t.me/examplecareers"
        batches = public_batches(jobs, lambda j: "🌟"*900, limit=2, footer=footer)
        self.assertEqual(len(batches), 2)
        self.assertEqual([j["key"] for _, group in batches for j in group], ["0", "1"])
        self.assertTrue(all(msg.count(footer)==1 and len(msg.encode("utf-16-le"))//2<=3600 for msg,_ in batches))
