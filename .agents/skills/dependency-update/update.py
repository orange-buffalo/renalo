"""Linux, Python 3.11+. Only `run` and its `resume` steps may publish or merge."""
import argparse
from collections import Counter
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET

import android_sdk
import bun
import electron
import gh_client
import gradle
import indirect
import investigate
import jdk
import pins
import progress
import pypi
import sources
from github import PullRequest, fetch, runner_lifecycle
from progress import event, save
from registry import SECONDS, decide, parallel, require, starvation, timestamp, utc

POLICY = ".agents/dependencies.json"
SKILL = ".agents/skills/dependency-update"


def execute(args, cwd=None, **kwargs):
    return subprocess.check_output(args, cwd=cwd, stderr=subprocess.PIPE,
                                   text=True, timeout=180, **kwargs).strip()


def git(*args, cwd=None):
    return execute(["git", *args], cwd)


@contextmanager
def checkout(base):
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp).resolve() / "candidate"
        git("worktree", "add", "--quiet", "--detach", str(tree), base)
        try:
            progress.worktree(tree)
            yield tree
        finally:
            git("worktree", "remove", "--force", str(tree))
            progress.worktree(None)


def builder(cache, folder, sdkman_root=None):
    def run(args, cwd, extra):
        env = {k: os.environ[k] for k in ("PATH", "LANG", "JAVA_HOME", "TMPDIR",
                                         "GRADLE_RO_DEP_CACHE", "ANDROID_HOME", "ANDROID_SDK_ROOT") if k in os.environ}
        env.update(HOME=str(cache), GRADLE_USER_HOME=str(cache / "gradle"),
                   JAVA_TOOL_OPTIONS="-Duser.home=" + str(cache),
                   BUN_INSTALL_CACHE_DIR=str(cache / "bun"), **extra)
        if sdkman_root is not None:
            home = jdk.ensure(sdkman_root)
            env.update(JAVA_HOME=str(home), PATH=str(home / "bin") + os.pathsep + env["PATH"])
        if args[0] == "./gradlew":
            gradle.seed_distribution(cwd, cache / "gradle")
            if "--write-verification-metadata" in args:
                event("refresh Gradle dependencies and check artifact ages", timeoutSeconds=3600)
            elif "--dry-run" in args:
                event("Gradle strict verification dry run", timeoutSeconds=3600)
        with (folder / "build.log").open("a") as log:
            subprocess.run(args, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=3600)
    return run


def group(policy, key):
    return next((set(g) for g in policy.get("groups", []) if key in g), {key})


@contextmanager
def adapter(report, path, label):
    try:
        yield
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, ET.ParseError):
        # Keep raw specs, private registry URLs and credentials out of notifications.
        sources.record(report, path, label + ": check configuration or extend adapter")
        raise


def absent(root, path):
    """Confirm a Git deletion without following links or treating errors as absence."""
    try:
        for part in Path(path).parts:
            root = root / part
            if not stat.S_ISDIR(root.lstat().st_mode):
                return False
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def worktree_files(root):
    # With --cached and --deleted a missing tracked path has both H and R rows.
    listing = git("ls-files", "-tz", "--cached", "--others", "--deleted", "--exclude-standard", cwd=root)
    entries = listing.split("\0")
    files = {row[2:] for row in entries if row}
    for row in entries:
        if row.startswith("R ") and absent(root, row[2:]):
            files.discard(row[2:])
    return files


def plan_local(root, policy, report):
    event("inventory manifests, locks, tools and CI")
    files = worktree_files(root) - {SKILL + "/guard.gradle"}
    items = []
    if "python" in policy:
        with adapter(report, POLICY, "Python inputs and wheel locks"):
            inputs = pypi.paths(policy["python"])
            require(set(inputs) | set(inputs.values()) <= files, "missing or ignored Python inputs")
            items.extend(pypi.scan(root, policy["python"]))
    with adapter(report, POLICY, "Android SDK installers"):
        handled = android_sdk.scan(root, files, policy, items, report)
    sources.inspect(root, files, policy, report, handled)
    for path in policy.get("bun", []):
        with adapter(report, str(Path(path) / "package.json"), "Bun manifest or lock"):
            items.extend(bun.scan(root, path, report))
    with adapter(report, POLICY, "Electron runtime targets"):
        electron.configure(items, policy, report)
    if "gradle" in policy:
        config = policy["gradle"]
        with adapter(report, gradle.XML, "Gradle verification metadata"):
            gradle.inventory(root / gradle.XML)
        for item in gradle.scan(root, {"files": config["files"]},
                                lambda path: adapter(report, path, "Gradle declarations")):
            other = next((i for i in items if "archive" in i and i["id"] == item["id"]), None)
            if other:
                with adapter(report, POLICY, "Android SDK version alignment"):
                    require(other["current"] == item["current"], "inconsistent SDK versions")
                    other["paths"].extend(item["paths"])
            else:
                items.append(item)
        if config.get("wrapper"):
            with adapter(report, gradle.WRAPPER, "Gradle wrapper"):
                items.extend(gradle.scan(root, {"files": [], "wrapper": True}))
    if "delivery" in policy or policy.get("bun"):
        manifests = [str(Path(p) / "package.json") for p in policy.get("bun", [])]
        with adapter(report, POLICY, "delivery workflows, tools, images or Bun packageManager alignment"):
            items.extend(pins.scan(root, policy.get("delivery", {}), manifests))
    indirect.align_jdbc(policy, items, report)
    return items


def plan(root, policy, cutoff, history, report):
    items = plan_local(root, policy, report)
    require(not any(gap["source"] in ("Bun registry override", "registry configuration",
                                      "additional Gradle repository", "unreadable or linked input")
                    for gap in report.get("extensionsNeeded", [])), "unverified dependency source")
    keys = {i["id"] for i in items}
    require(items and len(items) == len(keys), "empty or duplicate dependency inventory")
    require(policy.get("manual", {}).keys() <= keys, "missing manual dependency")
    if report.get("runnerLabels"):
        report["runnerLifecycle"] = runner_lifecycle(report["runnerLabels"])
    observations = history.with_name("action-refs.json")
    refs = json.loads(observations.read_text()) if observations.exists() else {}
    event("check highest stable versions and publication dates", pins=len(items))
    parallel(progress.track_lookups(items, lambda i: decide(i, cutoff, policy, refs)), items)
    for item in items:
        if item.get("electronTargets"):
            event("verify Electron runtime archives", dependency=item["id"])
            electron.check(item, history.parent / "electron-archives")
        if item.get("jdbc"):
            indirect.check_jdbc(item, cutoff)
        if (item.get("reviewMajor") and item.get("latest")
                and item["latest"].split(".")[0] != item["current"].split(".")[0]):
            report.setdefault("majorReviews", []).append(migration_review(root, item))
        if item["status"] == "unknown":
            report.setdefault("unknownSources", []).append(item["id"])
    save(observations, refs)
    previous = json.loads(history.read_text()) if history.exists() else {}
    save(history, starvation(previous, items, policy.get("auditAfter", 3)))
    seen = set()
    for ids in policy.get("groups", []):
        require(set(ids) <= keys and not seen.intersection(ids), "invalid alignment group")
        seen.update(ids)
        members = [i for i in items if i["id"] in ids]
        require(not any(i.get("agentEdit") for i in members), "agent-edited pins cannot be grouped")
        if any(i["status"] not in ("ready", "current") for i in members) or len({
                i.get("alignment", i.get("latest")) for i in members}) != 1:
            for i in members:
                if i["status"] == "ready":
                    i.update(status="audit", reason="alignment group blocked")
    return items


def migration_review(root, item):
    """Surface deployment consumers even if the configured selector is a test fixture."""
    paths = sorted(item["paths"])
    names = [Path(path).name for path in paths]
    docs = []
    for path in worktree_files(root):
        file = root / path
        if file.suffix.lower() not in (".md", ".mdx", ".rst", ".adoc", ".txt"):
            continue
        if file.resolve() != file or not file.is_file():
            continue
        text = file.read_text(errors="replace").lower()
        if any(name.lower() in text for name in names) or item["name"].lower() in text:
            docs.append(path)
    review = dict(id=item["id"], selectors=paths, references=sorted(docs),
                  check="Trace deployment examples, persistent mounts, backup and upgrade or restore steps.")
    if item["name"] == "postgres" and int(item["current"].split(".")[0]) < 18 <= int(item["latest"].split(".")[0]):
        review["storage"] = ("PostgreSQL 18+ default: mount /var/lib/postgresql, not /var/lib/postgresql/data. "
                             "Check PGDATA overrides and commented examples. Existing data needs migration.")
    return review


def resolve(root, active, policy, cutoff, folder, run):
    files, graphs = set(), {}
    batch = [i for i in active if i["kind"] in ("maven", "plugin", "micronaut", "wrapper")]
    if batch:
        event("resolve Gradle graph", updates=len(batch))
        touched, graphs["gradle"] = gradle.apply(root, batch, cutoff, folder / "age", run,
                                                 policy["gradle"])
        files.update(touched)
    for path in policy.get("bun", []):
        batch = [i for i in active if i["kind"] == "bun" and i["path"] == path]
        if batch:
            event("resolve Bun lock and check transitives", project=path, updates=len(batch))
            git("diff", "--exit-code", "HEAD", "--", *(str(Path(path) / name)
                for name in ("package.json", "bun.lock", "biome.json")), cwd=root)
            touched, graphs["bun:" + path] = bun.apply(root, batch, cutoff, run)
            files.update(touched)
    batch = [i for i in active if i["kind"] in pins.KINDS]
    if batch:
        event("verify delivery pins, checksums and digests", updates=len(batch))
        # Jib pins can share a file with Gradle; apply after offset-based edits.
        untouched = {path for i in batch for path in i["paths"]} - files
        if untouched:
            git("diff", "--exit-code", "HEAD", "--", *untouched, cwd=root)
        files.update(pins.apply(root, batch, policy.get("delivery", {}), cutoff))
        graphs["delivery"] = batch
    save(folder / "graphs.json", graphs)
    return files


def stage(root, base, files):
    require(git("rev-parse", "HEAD", cwd=root) == base, "worktree HEAD moved")
    git("add", "--", *sorted(files), cwd=root)
    changed = git("diff", "--cached", "--no-renames", "--name-only", "-z", cwd=root)
    require(changed and set(changed.rstrip("\0").split("\0")) <= files, "unexpected staged changes")
    git("diff", "--cached", "--check", cwd=root)
    git("diff", "--exit-code", cwd=root)
    require(not git("ls-files", "--others", "--exclude-standard", cwd=root), "unexpected files")
    return git("write-tree", cwd=root)


def selected(root, paths):
    if not paths:
        return set()
    return set(git("ls-files", "-z", "--", *paths, cwd=root).rstrip("\0").split("\0")) - {""}


def pause(root, folder, policy, active, fixed, report, allow_fix):
    failure = "gate" if allow_fix else "resolution"
    event("prepare investigation evidence", failure=failure)
    config = policy.get("investigator", {})
    editable = selected(root, config.get("editable")) if allow_fix else set()
    investigate.prepare(root, folder, active, fixed,
                        selected(root, config.get("sources")) | editable, editable)
    save(folder / "checkpoint.json", dict(fixed=fixed, editable=sorted(editable)))
    report.update(request=f"{folder.parent.name}:{folder.name}", failure=failure,
                  evidence=f"{folder.parent.name}/{folder.name}/evidence")
    return "investigation-required"


def accept(folder, report, policy, active, result):
    checkpoint = json.loads((folder / "checkpoint.json").read_text())
    fixed = checkpoint["fixed"]
    investigate.validate(result, active, fixed, report["failure"] == "gate")
    if result["action"] == "fix":
        investigate.apply_edits(folder / "evidence/source", result, checkpoint["editable"], check_only=True)
    save(folder / "decision.json", result)
    require(result["action"] != "stop", "investigation needs review")
    key = result["id"]
    event("investigation complete", action=result["action"], dependency=key)
    if result["action"] == "fix":
        fixed[key] = result
        report["fixes"].append(key)
    else:
        excluded = group(policy, key)
        for item in active:
            if item["id"] in excluded:
                report["exclusions"][item["id"]] = result["reason"]
                fixed.pop(item["id"], None)
        active = [i for i in active if i["id"] not in excluded]
        event("exclude incompatible group", excluded=sorted(excluded), remaining=len(active))
    for field in ("request", "failure", "evidence"):
        del report[field]
    return active, fixed


def clean_base(base, sha):
    require(git("branch", "--show-current") == base and git("rev-parse", "HEAD") == sha
            and not git("status", "--porcelain"), "local base dirty or moved")


def workflow(mode, policy, state, folder, report, response=None):
    if mode == "inventory":
        items = plan_local(Path.cwd(), policy, report)
        save(folder / "inventory.json", items)
        report["pins"] = len(items)
        return "inventory"
    gate, base = policy["gate"], policy["base"]
    if gate["type"] == "inventory-only" and mode != "scan":
        report["diagnostic"] = "Inventory-only policy: use inventory or scan. Verification and automation need a build gate."
        return "blocked"
    require(gate["type"] in ("github", "local", "inventory-only"), "configure a build gate")
    delivery = policy.get("delivery", {})
    if (gate["type"] == "github" or delivery.get("workflows") or delivery.get("sdkman") or "gradle" in policy
            or any(i["name"] in ("oven/bun", "eclipse-temurin") for i in delivery.get("images", []))):
        event("check GitHub credentials")
        gh_client.authenticate()
    branch = "chore/deps-" + folder.name
    pr = None
    sha = git("rev-parse", "HEAD")
    if mode == "run":
        if gate["type"] == "github":
            event("fetch GitHub base", branch=base)
            fetch(gate["repo"], base, execute)
            sha = git("rev-parse", "FETCH_HEAD")
            pr = PullRequest(gate["repo"], branch, base, sha, gate, execute)
        else:
            clean_base(base, sha)
            require(gate["commands"], "empty local gate")
    if mode != "scan":
        event("verify committed policy and runner", commit=sha)
        require(Path(POLICY).is_file() and Path(SKILL, "update.py").is_file(),
                "install the policy and runner first")
        git("diff", "--exit-code", sha, "--", POLICY, SKILL)
        git("ls-files", "--error-unmatch", "--", POLICY, SKILL + "/update.py")
        require(not git("ls-files", "--others", "--exclude-standard", "--", POLICY, SKILL),
                "install and commit the policy and runner first")
    previous, fixed = sha, {}
    if response is not None:
        require(mode == "run" and sha == report["base"], "base advanced during investigation")
        if pr and report.get("pr"):
            previous, pr.url = report["head"], report["pr"]
            pr.view(previous)
        cutoff = timestamp(report["cutoff"])
        items = json.loads((folder / "plan.json").read_text())
        active = [i for i in items if i["id"] in report["active"]]
        active, fixed = accept(folder / str(report["attempts"]), report, policy, active, response)
    else:
        cutoff = time.time() - max(SECONDS, policy.get("cooldown", SECONDS))
        report.update(base=sha, cutoff=utc(cutoff), exclusions={}, fixes=[], attempts=0)
        if mode == "scan":
            items = plan(Path.cwd(), policy, cutoff, state / "history.json", report)
        else:
            with checkout(sha) as tree:
                items = plan(tree, policy, cutoff, state / "history.json", report)
        save(folder / "plan.json", items)
        report["counts"] = dict(Counter(i["status"] for i in items))
        report["attention"] = [i["id"] for i in items if i["status"] in ("unknown", "audit")]
        ready = [i for i in items if i["status"] == "ready"]
        edits = [i["id"] for i in ready if i.get("agentEdit")]
        if edits:
            report["agentUpdates"] = edits
            report["attention"].extend(edits)
            overrides = {indirect.HELPER_KEYS[i["name"]]: f'{i["name"]}:{i["latest"]}' for i in ready
                         if i.get("helper") and i["name"] in indirect.HELPER_KEYS}
            if overrides:
                report["helperOverrides"] = overrides
        active = [i for i in ready if not i.get("agentEdit")]
        event("eligibility decided", eligible=len(ready), pins=len(items))
        if mode != "scan" and any(gap["path"] in policy.get("androidArchives", [])
                                  for gap in report.get("extensionsNeeded", [])):
            report["diagnostic"] = "Review Android installer sources before applying updates. Nothing was applied."
            return "agent-updates-required"
        if mode != "scan" and report.get("selectorReview"):
            report["diagnostic"] = "Review Testcontainers selectors before applying updates. Nothing was applied."
            return "agent-updates-required"
        if edits and (mode == "run" or (mode == "verify" and not active)):
            report["diagnostic"] = ("Some selectors require agent edits. Nothing was applied. "
                                    "Check plan.json and follow the agent update steps in SETUP.md.")
            return "agent-updates-required"
        if mode == "scan" or not active:
            return "scanned" if mode == "scan" else "no-updates"
    if pr and not report.get("pr"):
        event("check for existing dependency PR")
        existing = pr.check_open()
        if existing:
            report["pr"] = existing
            raise ValueError("resolve existing dependency PR first")

    while active:
        report["attempts"] += 1
        attempt = folder / str(report["attempts"])
        attempt.mkdir()
        with checkout(sha) as root:
            run = builder(state / "build-home", attempt, root if delivery.get("sdkman") else None)
            report["active"] = [i["id"] for i in active]
            event("build clean candidate", updates=len(active), branch=branch)
            save(folder / "summary.json", report)
            try:
                files = resolve(root, active, policy, cutoff, attempt, run)
            except (ValueError, subprocess.CalledProcessError) as exc:
                if mode != "run":
                    raise
                with (attempt / "build.log").open("a") as log:
                    print(exc, file=log)
                return pause(root, attempt, policy, active, fixed, report, False)
            else:
                for fix in fixed.values():
                    editable = selected(root, policy["investigator"]["editable"])
                    files.update(investigate.apply_edits(root, fix, editable))
                event("validate candidate diff", files=len(files))
                tree = stage(root, sha, files)
                if mode == "verify":
                    return "verified"
                if pr:
                    message = "chore: update dependencies" if previous == sha else "fix: adjust dependency batch"
                    head = git("commit-tree", tree, "-p", previous, "-m", message)
                    git("update-ref", "refs/heads/" + branch, head, "" if previous == sha else previous)
                    body = "UTC cutoff: " + report["cutoff"] + "\n\n" + "\n".join(
                        f"- `{i['id']}` {i['current']} → {i['latest']} ({i['published']})"
                        + (f" `{i['identity']}`" if "identity" in i else "") for i in active)
                    event("publish candidate", branch=branch, candidate=head)
                    pr.publish(head, previous, body)
                    previous = head
                    report.update(pr=pr.url, head=head)
                    save(folder / "summary.json", report)
                    event("waiting for GitHub checks", required=gate["required"])
                    if pr.wait(head, attempt):
                        event("recheck PR head, reviews and merge eligibility")
                        report["merged"] = pr.merge(head)
                        return "merged"
                else:
                    try:
                        for number, command in enumerate(gate["commands"], 1):
                            require(isinstance(command, list) and command, "invalid command")
                            event("local build gate", commandNumber=number, total=len(gate["commands"]),
                                  timeoutSeconds=3600)
                            run(command, root, {})
                    except subprocess.CalledProcessError:
                        pass
                    else:
                        require(stage(root, sha, files) == tree, "build changed inputs")
                        head = git("commit-tree", tree, "-p", sha, "-m", "chore: update dependencies")
                        git("branch", branch, head)
                        clean_base(base, sha)
                        event("fast-forward verified local base")
                        git("merge", "--ff-only", head)
                        report["merged"] = head
                        return "merged"
                return pause(root, attempt, policy, active, fixed, report, True)
    report["active"] = []
    if pr and pr.url:
        event("close PR with no eligible updates")
        pr.view(previous)
        pr.gh("pr", "close", pr.url, "--comment", "All candidates excluded; see the updater report.")
    return "excluded"


def main():
    os.environ.update(GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["inventory", "scan", "verify", "run", "status", "resume"])
    parser.add_argument("request", nargs="?", help="resume: request ID; supply decision JSON on stdin")
    parser.add_argument("--after", help="status: wait up to 30 seconds for progress past this cursor")
    args = parser.parse_args()
    mode = args.mode
    if (mode == "resume") != bool(args.request):
        parser.error("only resume takes a required investigation request ID")
    if args.after and mode != "status":
        parser.error("--after is only valid with status")
    os.umask(0o077)
    require(Path(git("rev-parse", "--show-toplevel")) == Path.cwd(), "run from repository root")
    state = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")) / "dependency-update"
    if mode == "status":
        print(json.dumps(progress.listen(state, args.after)))
        return 0
    if mode == "resume":
        raw = sys.stdin.buffer.read(16385)
        require(len(raw) <= 16384, "oversize decision")
        response = json.loads(raw)
        require(isinstance(response, dict), "expected a decision object")
    state.mkdir(mode=0o700, exist_ok=True)
    with (state / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if mode == "resume":
            latest = progress.snapshot(state)
            if latest["status"] != "investigation-required" or latest.get("request") != args.request:
                parser.error("no matching pending investigation; check status")
            folder = state / latest["report"]
            report = json.loads((folder / "summary.json").read_text())
            require(report["mode"] == "run" and report["request"] == args.request
                    and report.pop("status") == "investigation-required", "stale request")
            with progress.recording(folder, report):
                return perform("run", state, folder, report, response)
        folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-", time.gmtime()), dir=state))
        (state / "build-home").mkdir(exist_ok=True)
        report = {"report": folder.name, "mode": mode}
        with progress.recording(folder, report):
            return perform(mode, state, folder, report)


def perform(mode, state, folder, report, response=None):
    try:
        if mode == "inventory" and not os.path.lexists(POLICY):
            sources.record(report, POLICY, "missing dependency policy")
            policy = {}
        else:
            policy = json.loads(Path(POLICY).read_text())
        report["status"] = workflow(mode, policy, state, folder, report, response)
    except Exception as exc:
        with (folder / "error.log").open("w") as log:
            traceback.print_exc(file=log)
            if isinstance(exc, subprocess.CalledProcessError):
                print(exc.stderr, file=log)
        report.update(status="blocked", error=type(exc).__name__)
    followups = []
    if report.get("extensionsNeeded"):
        report["notice"] = "Incomplete dependency coverage. Some sources were not checked. See SETUP.md for integration."
        followups.append("complete-coverage")
    elif report.get("unknownSources"):
        report["notice"] = "Missing release evidence. Defer the affected pins and check the registry results."
    if any(row["status"] != "listed" for row in report.get("runnerLifecycle", [])):
        report["notice"] = (report.get("notice", "") + " Check hosted runner support and announcements "
                             "in runnerLifecycle. No runner label was changed.").strip()
    if report.get("majorReviews"):
        report["notice"] = (report.get("notice", "") + " Review deployment and persistent data implications "
                             "in majorReviews before changing major versions.").strip()
    if report.get("selectorReview"):
        report["notice"] = (report.get("notice", "") + " Review Testcontainers selectors, verify each runtime "
                            "and refresh the fingerprint after checking the helper list. See SETUP.md.").strip()
    if report.get("error") == "ProvisioningError":
        report["diagnostic"] = "SDKMAN could not prepare the pinned JDK. Check SDKMAN and the exact candidate."
    elif report.get("error") and report["error"] not in (
            "GitHubAuthRequired", "GitHubRequestFailed", "CalledProcessError", "TimeoutExpired"):
        followups.append("investigate-local-and-shared-runner")
    if followups:
        report["followUps"] = followups
        event("dependency follow-up needed", followUps=followups)
    save(folder / "summary.json", report)
    event(report["status"])
    brief = {k: v for k, v in report.items() if k != "active"}
    print(json.dumps(brief))
    return {"blocked": 1, "investigation-required": 2}.get(report["status"], 0)


if __name__ == "__main__":
    sys.exit(main())
