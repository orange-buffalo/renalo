"""Push only a dedicated branch. Bind approvals and logs to the current PR head."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import gh_client
from progress import event
from registry import require, utc


def fetch(repo, base, run):
    require(re.fullmatch(r"[\w.-]+/[\w.-]+", repo), "invalid GitHub repository")
    for option in ([], ["--push"]):
        url = run(["git", "remote", "get-url", *option, "origin"]).removesuffix(".git")
        require(url in ("https://github.com/" + repo, "git@github.com:" + repo),
                "unexpected origin")
    gh_client.transport(repo, "fetch", "--no-tags", "refs/heads/" + base)


def runner_lifecycle(labels):
    """Check literal labels against the published table and open announcements."""
    names = sorted({row["label"] for row in labels})
    if not names:
        return []
    event("check hosted runner support and retirement announcements")
    try:
        readme = gh_client.call("api", "--hostname", "github.com", "-H",
                                "Accept: application/vnd.github.raw+json",
                                "repos/actions/runner-images/contents/README.md").decode()
        rows = readme.split("\n## Available Images\n", 1)[1].split("\n#", 1)[0]
        listed = {label: line.lower() for line in rows.splitlines() if line.startswith("|")
                  and len(line.split("|")) >= 6 for label in re.findall(r"`([^`]+)`", line.split("|")[3])}
        pages = json.loads(gh_client.call("api", "--hostname", "github.com", "--paginate", "--slurp",
                                         "repos/actions/runner-images/issues?labels=Announcement&state=open&per_page=100"))
        require(listed and isinstance(pages, list) and pages and all(isinstance(p, list) for p in pages),
                "unexpected runner catalog")
        notices = {}
        for page in pages:
            for issue in page:
                require(isinstance(issue, dict) and type(issue["number"]) is int
                        and isinstance(issue["title"], str), "unexpected runner announcement")
                if "pull_request" not in issue:
                    notices[issue["number"]] = issue["title"].lower()
    except (gh_client.GitHubRequestFailed, gh_client.GitHubAuthRequired, ValueError, KeyError,
            IndexError, TypeError):
        return [dict(label=name, status="unknown") for name in names]

    results = []
    for name in names:
        os_name, version, *_ = name.split("-")
        major = version.split(".")[0]
        # Announcements use both YAML labels and prose, e.g. "Ubuntu 22 based runners".
        line = rf"\b{os_name}[- ]+(?:server )?{major}\b"
        issues = [number for number, title in notices.items()
                  if re.search(r"deprecat|retir|unsupported|brownout|end.of.(?:life|support)|remov", title)
                  and (re.search(line, title) or (os_name in title and not re.search(r"\b\d{2,4}\b", title)))]
        status = "listed" if name in listed else "unlisted"
        if issues or re.search(r"deprecat|retir|preview|beta", listed.get(name, "")):
            status = "review"
        results.append(dict(label=name, status=status, announcements=sorted(issues)))
    return results


def check_progress(pr, required):
    checks = []
    for check in pr["statusCheckRollup"]:
        if check["__typename"] == "CheckRun":
            name = check["workflowName"] + "/" + check["name"]
            row = dict(name=name, state=check.get("conclusion") or check["status"])
            match = re.search(r"/actions/runs/(\d+)", check.get("detailsUrl") or "")
            if match:
                row["run"] = match[1]
            checks.append(row)
        elif check["__typename"] == "StatusContext":
            checks.append(dict(context=check.get("context"), state=check["state"]))
    missing = sorted(set(required) - {c.get("name") for c in checks})
    return dict(checks=checks, missing=missing, mergeState=pr["mergeStateStatus"])


def verdict(pr, required):
    checks = pr["statusCheckRollup"]
    seen, failed, waiting = set(), set(), False
    for check in checks:
        if check["__typename"] == "CheckRun":
            name = check["workflowName"] + "/" + check["name"]
            seen.add(name)
            if check["status"] != "COMPLETED":
                waiting = True
            elif check["conclusion"] == "FAILURE":
                match = re.search(r"/actions/runs/(\d+)", check["detailsUrl"])
                require(match, "failure has no Actions logs")
                failed.add(match[1])
            else:
                require(check["conclusion"] == "SUCCESS", "non-green check " + name)
        elif check["__typename"] == "StatusContext":
            require(check["state"] in ("PENDING", "EXPECTED", "SUCCESS"), "non-green commit status")
            waiting |= check["state"] != "SUCCESS"
        else:
            raise ValueError("unrecognized GitHub check")
    if waiting or not checks or not set(required) <= seen:
        return None
    return sorted(failed)


def check_publication(branch, title, body, base, head):
    local = Path(__file__).resolve().parents[1] / "privacy-review/scan.py"
    scanner = Path(os.environ.get("DEPENDENCY_PRIVACY_SCANNER", local))
    require(scanner.is_absolute() and scanner.is_file(), "missing privacy scanner for publication")
    command = [sys.executable, "-IB", str(scanner)]
    for scope, text in [(("--text",), value) for value in (branch, title, body)] + [
            (("--outgoing", base, "--tip", head), "")]:
        result = subprocess.run([*command, *scope], input=text.encode(), timeout=90,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        require(result.returncode == 0, "privacy review required before publication")


class PullRequest:
    def __init__(self, repo, branch, base, sha, policy, run):
        require(re.fullmatch(r"[\w.-]+/[\w.-]+", repo), "invalid GitHub repository")
        require(policy["required"], "name the expected workflow/job checks")
        self.repo, self.branch, self.base, self.sha = repo, branch, base, sha
        self.policy, self.run, self.url = policy, run, None

    def gh(self, *args, **kwargs):
        return self.run(["gh", *args], **kwargs)

    def check_open(self):
        pulls = json.loads(self.gh("pr", "list", "--repo", self.repo, "--base", self.base,
                                   "--state", "open", "--limit", "1000", "--json",
                                   "headRefName,isCrossRepository,url"))
        return next((pr["url"] for pr in pulls if not pr["isCrossRepository"]
                     and pr["headRefName"].startswith("chore/deps-")), None)

    def view(self, head):
        fields = ("baseRefName,baseRefOid,headRefOid,headRefName,isCrossRepository,isDraft,"
                  "state,statusCheckRollup,reviewDecision,mergeStateStatus,number,title,body")
        pr = json.loads(self.gh("pr", "view", self.url, "--json", fields))
        require(pr["headRefName"] == self.branch and pr["headRefOid"] == head
                and pr["baseRefName"] == self.base and pr["baseRefOid"] == self.sha
                and not pr["isCrossRepository"] and not pr["isDraft"] and pr["state"] == "OPEN",
                "PR changed or base advanced")
        return pr

    def publish(self, head, previous, body):
        title = "chore: update dependencies"
        if self.url:
            title = self.view(previous)["title"]
        check_publication(self.branch, title, body, self.sha, head)
        gh_client.transport(self.repo, "push", f"{head}:refs/heads/{self.branch}")
        if self.url:
            self.gh("pr", "edit", self.url, "--body-file", "-", input=body)
        else:
            self.url = self.gh("pr", "create", "--repo", self.repo, "--base", self.base,
                               "--head", self.branch, "--title", title,
                               "--body-file", "-", input=body)
            require(re.fullmatch(f"https://github.com/{re.escape(self.repo)}/pull/[0-9]+", self.url),
                    "unexpected PR URL")
        published = self.view(head)
        require(published["title"] == title and published["body"].replace("\r\n", "\n") == body,
                "published PR text changed; inspect the existing PR")

    def wait(self, head, folder):
        timeout = self.policy.get("timeout", 3600)
        end = time.monotonic() + timeout
        deadline = utc(time.time() + timeout)
        while time.monotonic() < end:
            pr = self.view(head)
            event("GitHub checks", deadline=deadline, pollSeconds=20,
                  **check_progress(pr, self.policy["required"]))
            failures = verdict(pr, self.policy["required"])
            if failures is not None:
                if failures:
                    for run_id in failures:
                        event("verify failed CI run and collect logs", run=run_id)
                        details = json.loads(self.gh("api", f"repos/{self.repo}/actions/runs/{run_id}"))
                        require(details["event"] == "pull_request" and details["head_sha"] == head,
                                "logs from a different run")
                        logs = self.gh("run", "view", run_id, "--repo", self.repo, "--log-failed")
                        require(logs, "no failed check logs")
                        with (folder / "build.log").open("a") as stream:
                            print(logs, file=stream)
                    return False
                if pr["mergeStateStatus"] != "UNKNOWN":
                    return True
            time.sleep(20)
        raise TimeoutError("CI incomplete or required check absent")

    def merge(self, head):
        pr = self.view(head)
        require(verdict(pr, self.policy["required"]) == [] and pr["mergeStateStatus"] == "CLEAN"
                and pr["reviewDecision"] in ("", None, "APPROVED"), "merge blocked or review needed")
        result = json.loads(self.gh("api", "--method", "PUT",
                                    f"repos/{self.repo}/pulls/{pr['number']}/merge",
                                    "-f", "merge_method=squash", "-f", "sha=" + head))
        require(result["merged"], "GitHub refused merge")
        return result["sha"]
