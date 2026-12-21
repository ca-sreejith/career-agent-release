import contextlib
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import apify_connection_check as probe


class ApifyConnectionCheckTests(unittest.TestCase):
    @patch.object(probe, "request")
    def test_only_readiness_calls_and_no_sensitive_output(self, request):
        request.side_effect = [
            {"data": {"id": "PRIVATE-ID"}},
            {"data": {"username": "curious_coder", "name": "linkedin-jobs-scraper",
                      "untrusted": "PRIVATE-RESPONSE"}},
            {"valid": True},
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            probe.check("SECRET-TOKEN")
        self.assertEqual([args.args[0] for args in request.call_args_list],
                         ["/users/me/identity", probe.ACTOR_PATH, probe.ACTOR_PATH + "/validate-input"])
        self.assertNotIn("SECRET-TOKEN", output.getvalue())
        self.assertNotIn("PRIVATE-", output.getvalue())
        self.assertIn("No Actor started", output.getvalue())

    @patch.object(probe, "request")
    def test_missing_token_never_calls_api(self, request):
        with self.assertRaises(probe.ConnectionCheckError):
            probe.check("")
        request.assert_not_called()

    @patch.object(probe, "build_opener")
    def test_request_methods_and_capped_schema_only(self, opener):
        opener.return_value.open.return_value.__enter__.return_value = io.BytesIO(b'{"valid":true}')
        probe.request(probe.ACTOR_PATH + "/validate-input", "secret")
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.full_url, probe.BASE + probe.ACTOR_PATH + "/validate-input")
        self.assertEqual(req.get_header("Authorization"), "Bearer secret")
        self.assertEqual(json.loads(req.data)["limitPerSource"], 10)
        self.assertEqual(json.loads(req.data)["datePosted"], "pastWeek")
        self.assertFalse(json.loads(req.data)["splitByLocation"])
        self.assertFalse(json.loads(req.data)["scrapeCompany"])

    @patch.object(probe, "build_opener")
    def test_actor_run_endpoint_is_blocked(self, opener):
        with self.assertRaises(probe.ConnectionCheckError):
            probe.request(probe.ACTOR_PATH + "/runs", "secret")
        opener.assert_not_called()

    @patch.object(probe, "build_opener")
    def test_errors_never_expose_response_or_token(self, opener):
        opener.return_value.open.side_effect = HTTPError("https://example.com/secret", 401, "SECRET", {}, None)
        with self.assertRaisesRegex(probe.ConnectionCheckError, r"^Apify API returned HTTP 401\.$"):
            probe.request("/users/me/identity", "secret")

    @patch.object(probe, "request")
    def test_unexpected_actor_blocks_input_validation(self, request):
        request.side_effect = [{"data": {"id": "private"}},
                               {"data": {"name": "different"}}]
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(probe.ConnectionCheckError):
            probe.check("secret")
        self.assertEqual(request.call_count, 2)

    @patch.object(probe, "request")
    def test_invalid_input_fails(self, request):
        request.side_effect = [{"data": {"id": "private"}},
                               {"data": {"name": "linkedin-jobs-scraper", "username": "curious_coder"}},
                               {"valid": False}]
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(probe.ConnectionCheckError):
            probe.check("secret")
