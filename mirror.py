#!/usr/bin/env python3
"""Mirror your public, non-fork GitHub repositories to GitLab."""

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

MARKER = "Mirror of "
REFSPECS = ["+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*"]
ATTEMPTS = 5


class HttpError(Exception):
    def __init__(self, status, method, path, body):
        # The path can hold the account name, so it is left out of the message.
        super().__init__(f"{method} failed with HTTP {status}: {body[:200]}")
        self.status = status


def request(base, headers, method, path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(base + path, data=body, method=method)
    req.add_header("User-Agent", "repo-mirror")
    req.add_header("Content-Type", "application/json")
    for key, value in headers.items():
        req.add_header(key, value)
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                raw = response.read()
            break
        except urllib.error.HTTPError as error:
            if error.code != 429 or attempt == ATTEMPTS:
                raise HttpError(error.code, method, path, error.read().decode(errors="replace"))
            # A rate-limited request was not carried out, so any method can be sent again.
            wait = error.headers.get("Retry-After", "")
            time.sleep(min(int(wait), 120) if wait.isdigit() else 60)
    return json.loads(raw) if raw else None


class Target:
    def __init__(self, token):
        self.token = token
        self.base = os.environ.get(self.url_variable, self.default_url)
        self.user = self.api("GET", "/user")[self.login_field]

    def api(self, method, path, data=None):
        return request(self.base, self.auth(), method, path, data)

    def find(self, name):
        try:
            return self.api("GET", self.repo_path(name))
        except HttpError as error:
            if error.status == 404:
                return None
            raise

    def prepare(self, name):
        """Hook for anything that would block a forced push."""


class GitLab(Target):
    name = "GitLab"
    url_variable = "GITLAB_API"
    default_url = "https://gitlab.com/api/v4"
    login_field = "username"
    git_user = "oauth2"

    def auth(self):
        return {"PRIVATE-TOKEN": self.token}

    def repo_path(self, name):
        return "/projects/" + urllib.parse.quote(f"{self.user}/{name}", safe="")

    def create(self, name, description):
        return self.api("POST", "/projects", {"name": name, "path": name, "description": description,
                                              "visibility": "public"})

    def clone_url(self, repo):
        return repo["http_url_to_repo"]

    def prepare(self, name):
        # GitLab protects the default branch, which rejects rewritten history.
        for branch in self.api("GET", self.repo_path(name) + "/protected_branches"):
            quoted = urllib.parse.quote(branch["name"], safe="")
            self.api("DELETE", f"{self.repo_path(name)}/protected_branches/{quoted}")

    def set_default_branch(self, name, branch):
        self.api("PUT", self.repo_path(name), {"default_branch": branch})


def git(args, credentials=None, cwd=None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if credentials:
        # Passed through the environment so the token never shows up in a URL or argument list.
        basic = base64.b64encode(":".join(credentials).encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraHeader",
                   GIT_CONFIG_VALUE_0=f"Authorization: Basic {basic}")
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)


def source_repos(owner, token):
    base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    page = 1
    while True:
        batch = request(base, headers, "GET", f"/users/{owner}/repos?type=owner&per_page=100&page={page}")
        for repo in batch:
            if not repo["private"] and not repo["fork"]:
                yield repo
        if len(batch) < 100:
            return
        page += 1


def mirror(repo, clone, target):
    name = repo["name"]
    marker = MARKER + repo["html_url"]
    existing = target.find(name)
    if existing is None:
        summary = repo.get("description") or ""
        target.create(name, f"{marker} - {summary}".rstrip(" -")[:255])
        existing = target.find(name)
    elif not (existing.get("description") or "").startswith(marker):
        # Never overwrite a repository this script did not create.
        raise RuntimeError(f"a repository with this name exists and its description does not start with '{marker}'")

    url = target.clone_url(existing)
    credentials = (target.git_user, target.token)

    def push(*extra):
        result = git(["push", *extra, url, *REFSPECS], credentials, cwd=clone)
        if result.returncode:
            raise RuntimeError("git push failed: " + result.stderr.replace(target.user, "***").strip())

    target.prepare(name)
    # Push first and prune second: the old default branch cannot be deleted while it is still the default.
    push()
    target.set_default_branch(name, repo["default_branch"])
    target.prepare(name)
    push("--prune")


def main():
    owner = os.environ.get("MIRROR_OWNER")
    if not owner:
        sys.exit("Set MIRROR_OWNER to the GitHub account to mirror.")
    skip = set(os.environ.get("MIRROR_SKIP", "").split())
    github_token = os.environ.get("GITHUB_TOKEN")

    targets = []
    failures = []
    for cls in (GitLab,):
        token = os.environ.get(cls.name.upper() + "_TOKEN")
        if not token:
            print(f"{cls.name}: no token set, skipping")
            continue
        try:
            targets.append(cls(token))
        except (HttpError, OSError) as error:
            failures.append(f"{cls.name}: cannot sign in: {error}")
    if not targets and not failures:
        sys.exit("No tokens set. Add GITLAB_TOKEN.")

    for repo in source_repos(owner, github_token) if targets else []:
        name = repo["name"]
        if name in skip:
            continue
        with tempfile.TemporaryDirectory() as clone:
            result = git(["clone", "--quiet", "--mirror", repo["clone_url"], clone])
            if result.returncode:
                failures.append(f"{name}: clone failed: {result.stderr.strip()}")
                continue
            if not git(["for-each-ref", "refs/heads"], cwd=clone).stdout:
                print(f"{name}: empty, skipping")
                continue
            for target in targets:
                try:
                    mirror(repo, clone, target)
                    print(f"{name} -> {target.name}: ok", flush=True)
                except (HttpError, RuntimeError, OSError) as error:
                    failures.append(f"{name} -> {target.name}: {error}")

    for failure in failures:
        print(f"::error::{failure}".replace("\n", " "))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
