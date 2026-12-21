"""Non-collecting Apify readiness check; deliberately cannot start Actors.

The public workflow emits only fixed status messages. No account IDs, token,
response bodies, personal information, job records or private state are logged.
"""
import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = "https://api.apify.com/v2"
ACTOR = "curious_coder~linkedin-jobs-scraper"
ACTOR_PATH = "/actors/" + ACTOR
PREVIEW_INPUT = {
    "keywords": "Chartered Accountant",
    "location": "India",
    "datePosted": "pastWeek",
    "limitPerSource": 10,
    "scrapeCompany": False,
    "splitByLocation": False,
}


class ConnectionCheckError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(path, token):
    # Restricted allowlist: only identity, public actor metadata and schema
    # validation; no run, dataset, billing or write endpoints.
    if path not in ("/users/me/identity", ACTOR_PATH, ACTOR_PATH + "/validate-input"):
        raise ConnectionCheckError("Unsupported API endpoint.")
    payload = json.dumps(PREVIEW_INPUT).encode() if path.endswith("/validate-input") else None
    req = Request(BASE + path, data=payload,
                  headers={"Authorization": "Bearer " + token,
                           "Accept": "application/json",
                           "Content-Type": "application/json"},
                  method="POST" if payload is not None else "GET")
    try:
        with build_opener(NoRedirect()).open(req, timeout=20) as response:
            result = json.load(response)
        if not isinstance(result, dict):
            raise ConnectionCheckError("Unexpected API response.")
        return result
    except HTTPError as exc:
        raise ConnectionCheckError("Apify API returned HTTP " + str(exc.code) + ".") from None
    except ConnectionCheckError:
        raise
    except Exception:
        raise ConnectionCheckError("Apify API connection or response failed.") from None


def check(token):
    if not token or any(c.isspace() for c in token):
        raise ConnectionCheckError("APIFY_API_TOKEN is missing or malformed.")
    identity = request("/users/me/identity", token).get("data")
    if not isinstance(identity, dict) or not identity.get("id"):
        raise ConnectionCheckError("API token identity could not be verified.")
    print("PASS: Apify API token authenticated.")
    actor = request(ACTOR_PATH, token).get("data")
    if not isinstance(actor, dict) or actor.get("username") != "curious_coder" or actor.get("name") != "linkedin-jobs-scraper" or actor.get("isDeprecated") is True:
        raise ConnectionCheckError("Expected current Actor could not be verified.")
    print("PASS: Requested Apify Actor is available.")
    if request(ACTOR_PATH + "/validate-input", token).get("valid") is not True:
        raise ConnectionCheckError("Actor input schema could not be validated.")
    print("PASS: India / Chartered Accountant / past week / 10-result input validated.")
    print("No Actor started; no jobs collected or published.")


def main():
    try:
        check(os.environ.get("APIFY_API_TOKEN", "").strip())
    except ConnectionCheckError as exc:
        print("CHECK FAILED: " + str(exc))
        return 1
    except Exception:
        print("CHECK FAILED: Unexpected readiness-check error.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
