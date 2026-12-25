"""Authenticated GitHub.com only. Never fall back to public HTTP."""
import base64
import functools
import os
import subprocess


class GitHubAuthRequired(RuntimeError):
    pass


class GitHubRequestFailed(RuntimeError):
    pass


@functools.cache
def authenticate():
    try:
        subprocess.run(["gh", "auth", "status", "--active", "--hostname", "github.com"],
                       timeout=45, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitHubAuthRequired("Authenticate gh for github.com before dependency maintenance") from exc


def call(*args, timeout=90):
    authenticate()
    try:
        return subprocess.check_output(["gh", *args], stderr=subprocess.PIPE, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        # Infrastructure failures must never trigger a compatibility investigation.
        raise GitHubRequestFailed("gh request failed: " + args[0]) from exc


def api(endpoint):
    if not endpoint.startswith("repos/"):
        raise ValueError("expected a GitHub repository endpoint")
    return call("api", "--hostname", "github.com", endpoint)


def download(repo, tag, name, path):
    call("release", "download", tag, "--repo", "github.com/" + repo,
         "--pattern", name, "--output", str(path), timeout=600)


def transport(repo, operation, *args):
    # Git 2.43 can fetch public refs without ever consulting a credential helper.
    # Send gh credentials on the first request, scoped to this HTTPS remote.
    url = "https://github.com/" + repo + ".git"
    token = call("auth", "token", "--hostname", "github.com", timeout=30).strip()
    if not token:
        raise GitHubAuthRequired("Missing gh credential")
    auth = base64.b64encode(b"x-access-token:" + token).decode("ascii")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_COUNT="1",
               GIT_CONFIG_KEY_0=f"http.{url}.extraHeader",
               GIT_CONFIG_VALUE_0="Authorization: Basic " + auth)
    subprocess.run(["git", "-c", "credential.helper=", "-c", "http.followRedirects=false",
                    operation, url, *args], env=env, stdout=subprocess.DEVNULL,
                   stderr=subprocess.PIPE, timeout=180, check=True)
