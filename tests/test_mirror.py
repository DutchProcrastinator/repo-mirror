"""Run mirror.py against a fake GitHub/GitLab API and local bare repositories."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "mirror.py"
# Distinctive values, so the tests can tell whether the output gives them away.
ACCOUNT = "mirroraccount"
TOKEN = "secret-token-value"


def git(*args, cwd=None):
    command = ["git", "-c", "user.name=user", "-c", "user.email=user@example.com", *args]
    return subprocess.run(command, cwd=cwd, check=True, capture_output=True, text=True).stdout


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def handle_any(self):
        state = self.server.state
        length = int(self.headers.get("Content-Length") or 0)
        data = json.loads(self.rfile.read(length)) if length else {}
        path = urllib.parse.unquote(self.path.split("?")[0])
        provider, _, rest = path.lstrip("/").partition("/")
        if state.get("limited"):
            state["limited"] -= 1
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.end_headers()
            return
        if provider == "github":
            return self.reply(state["source"])
        if rest == "user":
            if state.get("reject_token"):
                return self.reply({"message": "401 Unauthorized"}, 401)
            return self.reply({"login": ACCOUNT, "username": ACCOUNT})
        if rest.endswith("/protected_branches"):
            return self.reply([])
        if self.command == "POST":
            bare = state["root"] / provider / f"{data['name']}.git"
            git("init", "--quiet", "--bare", "-b", "main", str(bare))
            repo = {"description": data["description"], "clone_url": str(bare), "http_url_to_repo": str(bare)}
            state[provider][data["name"]] = repo
            return self.reply(repo, 201)
        name = rest.rsplit("/", 1)[-1]
        repo = state[provider].get(name)
        if repo is None:
            return self.reply({}, 404)
        if self.command in ("PATCH", "PUT"):
            git("symbolic-ref", "HEAD", f"refs/heads/{data['default_branch']}", cwd=repo["clone_url"])
        return self.reply(repo)

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = handle_any


class MirrorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "work"
        git("init", "--quiet", "-b", "main", str(self.work))
        self.commit("one")
        git("branch", "extra", cwd=self.work)
        git("tag", "v1", cwd=self.work)
        source = {"name": "demo", "private": False, "fork": False, "default_branch": "main",
                  "description": "A demo", "html_url": "https://example.com/user/demo",
                  "clone_url": str(self.work)}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        self.server.state = {"root": self.root, "source": [source], "gitlab": {}}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def commit(self, message):
        git("commit", "--quiet", "--allow-empty", "-m", message, cwd=self.work)

    def run_mirror(self, skip=""):
        url = f"http://127.0.0.1:{self.server.server_port}"
        env = dict(os.environ, MIRROR_OWNER="user", GITHUB_API_URL=f"{url}/github",
                   GITLAB_API=f"{url}/gitlab",
                   GITLAB_TOKEN=TOKEN, GITHUB_TOKEN="", MIRROR_SKIP=skip)
        return subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)

    def refs(self, path):
        return git("for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/tags", cwd=path)

    def assert_mirrored(self):
        self.assertEqual(self.refs(self.root / "gitlab" / "demo.git"), self.refs(self.work))

    def test_create_then_follow_rewrites_and_deletions(self):
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_mirrored()

        git("commit", "--quiet", "--amend", "--allow-empty", "-m", "rewritten", cwd=self.work)
        git("branch", "-D", "extra", cwd=self.work)
        git("tag", "-d", "v1", cwd=self.work)
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_mirrored()

    def test_retries_when_rate_limited(self):
        self.server.state["limited"] = 3
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_mirrored()

    def test_renamed_default_branch(self):
        self.run_mirror()
        git("branch", "-m", "main", "trunk", cwd=self.work)
        self.server.state["source"][0]["default_branch"] = "trunk"
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_mirrored()

    def test_leaves_unrelated_repository_alone(self):
        bare = self.root / "gitlab" / "demo.git"
        git("init", "--quiet", "--bare", str(bare))
        self.server.state["gitlab"]["demo"] = {"description": "Something else", "http_url_to_repo": str(bare)}
        result = self.run_mirror()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(self.refs(bare), "")

    def test_private_and_forks_are_not_mirrored(self):
        self.server.state["source"][0]["private"] = True
        self.server.state["source"].append(dict(self.server.state["source"][0], private=False, fork=True))
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.server.state["gitlab"], {})

    def add_source(self, name, clone_url):
        first = self.server.state["source"][0]
        self.server.state["source"].append(dict(first, name=name, clone_url=str(clone_url),
                                                html_url=f"https://example.com/user/{name}"))

    def assert_not_revealed(self, result):
        output = result.stdout + result.stderr
        for value in (ACCOUNT, TOKEN):
            self.assertNotIn(value, output)

    def test_rejected_push_fails_the_run_without_stopping_the_others(self):
        bare = self.root / "gitlab" / "demo.git"
        git("init", "--quiet", "--bare", "-b", "main", str(bare))
        hook = bare / "hooks" / "pre-receive"
        # The message names the account, as a real server's rejection can.
        hook.write_text(f"#!/bin/sh\necho 'denied for {ACCOUNT}' >&2\nexit 1\n")
        hook.chmod(0o755)
        self.server.state["gitlab"]["demo"] = {"description": "Mirror of https://example.com/user/demo",
                                               "http_url_to_repo": str(bare)}
        self.add_source("other", self.work)

        result = self.run_mirror()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("demo -> GitLab: git push failed", result.stdout)
        self.assertIn("other -> GitLab: ok", result.stdout)
        self.assertEqual(self.refs(self.root / "gitlab" / "other.git"), self.refs(self.work))
        self.assert_not_revealed(result)

    def test_skipped_and_empty_repositories_are_not_mirrored(self):
        empty = self.root / "empty"
        git("init", "--quiet", "-b", "main", str(empty))
        self.add_source("empty", empty)

        result = self.run_mirror(skip="unrelated demo")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("empty: empty, skipping", result.stdout)
        self.assertEqual(self.server.state["gitlab"], {})

    def test_failed_sign_in_fails_the_run(self):
        self.server.state["reject_token"] = True
        result = self.run_mirror()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("GitLab: cannot sign in: GET failed with HTTP 401", result.stdout)
        self.assertEqual(self.server.state["gitlab"], {})
        self.assert_not_revealed(result)


if __name__ == "__main__":
    unittest.main()
