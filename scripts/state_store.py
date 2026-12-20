"""Private, optimistic-concurrency delivery checkpoints. Never write to the code repo."""
import base64
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

STATE = Path("data/publishing-state.json")
SHA = Path("data/.publishing-state-sha")
STATE_PATH = "data/publishing-state.json"
API = "https://api.github.com"
BRANCH = "main"
HEX_SHA = re.compile(r"[0-9a-f]{40}")
COMMIT_IDENTITY = {"name": "github-actions[bot]", "email": "41898282+github-actions[bot]@users.noreply.github.com"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _atomic(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def validate_state(state):
    if not isinstance(state, dict) or not all(isinstance(state.get(k), dict)
        for k in ("jobs", "private_ca_jobs", "vacancy_queue")):
        raise RuntimeError("Private state missing required delivery history")
    return state


class StateStore:
    def __init__(self):
        self.repo = os.environ.get("CAREER_STATE_REPOSITORY", "").strip()
        self.repo_id = os.environ.get("CAREER_STATE_REPOSITORY_ID", "").strip()
        self.token = os.environ.get("CAREER_STATE_TOKEN", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", self.repo) or not self.repo_id.isdecimal() or not self.token:
            raise RuntimeError("Private state configuration missing")
        if self.repo.casefold() == os.environ.get("GITHUB_REPOSITORY", "").casefold():
            raise RuntimeError("State target must be a separate private repository")
        self.base = "/repos/" + self.repo
        self.opener = build_opener(NoRedirect())

    def request(self, path, method="GET", body=None, accept="application/vnd.github+json"):
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(API + self.base + path, data=payload, method=method, headers={
            "Authorization": "Bearer " + self.token, "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json",
            "User-Agent": "CareerAgent/1.0",
        })
        try:
            with self.opener.open(request, timeout=30) as response:
                return json.load(response)
        except HTTPError as exc:
            raise RuntimeError("Private state read/write rejected (HTTP %d)" % exc.code) from None
        except (URLError, OSError, ValueError):
            raise RuntimeError("Private state request failed") from None

    def assert_private(self):
        repo = self.request("")
        if repo.get("private") is not True or str(repo.get("id")) != self.repo_id:
            raise RuntimeError("State target is not the expected private repository")

    def fetch(self):
        self.assert_private()
        meta = self.request("/contents/" + STATE_PATH + "?ref=" + BRANCH,
                            accept="application/vnd.github.object+json")
        sha = meta.get("sha", "")
        if not HEX_SHA.fullmatch(sha):
            raise RuntimeError("Private state revision unavailable")
        blob = self.request("/git/blobs/" + sha)
        if blob.get("encoding") != "base64" or blob.get("sha") != sha:
            raise RuntimeError("Unexpected private state blob")
        try:
            state = validate_state(json.loads(base64.b64decode(blob["content"])))
        except (ValueError, KeyError, TypeError):
            raise RuntimeError("Private state could not be decoded") from None
        _atomic(STATE, json.dumps(state, indent=2, sort_keys=True).encode() + b"\n")
        _atomic(SHA, sha.encode() + b"\n")
        return state

    def persist(self, state):
        validate_state(state)
        try:
            previous = SHA.read_text().strip()
        except OSError:
            raise RuntimeError("State must be loaded before saving") from None
        if not HEX_SHA.fullmatch(previous):
            raise RuntimeError("Private state revision unavailable")
        self.assert_private()
        raw = json.dumps(state, indent=2, sort_keys=True).encode() + b"\n"
        current = self.request("/contents/" + STATE_PATH, method="PUT", body={
            "message": "Update career agent delivery state",
            "content": base64.b64encode(raw).decode("ascii"),
            "sha": previous, "branch": BRANCH,
            "author": COMMIT_IDENTITY, "committer": COMMIT_IDENTITY,
        })
        sha = current.get("content", {}).get("sha", "")
        if not HEX_SHA.fullmatch(sha):
            raise RuntimeError("State write returned no verified revision; stopping")
        _atomic(STATE, raw)
        _atomic(SHA, sha.encode() + b"\n")


def read_local():
    if not STATE.exists() or not SHA.exists():
        raise RuntimeError("Private state has not been loaded; publishing blocked")
    return validate_state(json.loads(STATE.read_text(encoding="utf-8")))


def save(state):
    if os.environ.get("MODE") == "publish":
        StateStore().persist(state)
    else:
        # A rehearsal must not update the active delivery ledger or polling history.
        _atomic(STATE, json.dumps(validate_state(state), indent=2, sort_keys=True).encode() + b"\n")


if __name__ == "__main__":
    try:
        StateStore().fetch()
        print("Private delivery state loaded; no state contents logged.")
    except Exception:
        raise SystemExit("Private delivery state unavailable. No publishing permitted.")
