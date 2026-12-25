"""Offline behavioral checks. All Git writes go to disposable repositories."""
from contextlib import chdir, redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import bun
import gh_client
import github
import gradle
import investigate
import pins
import progress
import registry
import sources
import update


class Gates(unittest.TestCase):
    def test_sdkman_cools_exact_temurin_asset_and_round_trips_candidate(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        rc = root / ".sdkmanrc"
        config = {"sdkman": True}
        text = "# java=25.0.4-tem\njava=25.0.5.0+8-tem\nmaven=3.9.9\n"
        rc.write_text(text)
        latest = "25.0.5.1+2"
        url = pins.jdk_url(latest)
        catalogue = b" | 26.0.1-tem\n | 25.0.5.1+2-tem\n | 25.0.5.0+8-tem\n | 25.0.6-ea-tem\n"
        release = dict(tag_name="jdk-" + latest, draft=False, prerelease=False,
                       published_at=registry.utc(5), assets=[dict(browser_download_url=url,
                       state="uploaded", updated_at=registry.utc(30))])
        self.addCleanup(pins.tool.cache_clear)
        with patch.object(pins, "request", return_value=catalogue), \
                patch.object(pins, "api", side_effect=map(json.dumps, [[{"name": "jdk-" + latest}], release])), \
                patch.object(pins, "broker", return_value=url) as broker:
            def check(cutoff):
                item, = pins.scan(root, config)
                return registry.decide(item, cutoff, {})
            self.assertEqual("cooling", check(29)["status"])
            row = check(30)
            self.assertEqual("ready", row["status"])
            self.assertEqual(latest, row["alignment"])
            self.assertEqual({".sdkmanrc"}, pins.apply(root, [row], config, 30))
            self.assertEqual(text.replace("25.0.5.0+8", latest), rc.read_text())
            self.assertEqual("current", check(30)["status"])
            broker.assert_called_with(latest + "-tem")
            broker.return_value = pins.jdk_url("25.0.5+8")
            self.assertEqual("unknown", check(30)["status"])
        for bad in (text + "java=25.0.4-tem\n", "java=25.0.5-amzn", "java=latest"):
            rc.write_text(bad)
            with self.assertRaisesRegex(ValueError, "literal java"):
                list(pins.scan(root, config))

    def test_builder_uses_worktree_sdkman_jdk_and_never_falls_back(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / ".sdkmanrc").write_text("java=25.0.4-tem\n")
        home = root / "java/25.0.4-tem"
        (home / "bin").mkdir(parents=True)
        (home / "bin/java").touch()
        with patch.dict(os.environ, SDKMAN_CANDIDATES_DIR=str(root)):
            run = update.builder(root, root, root)
            run(["sh", "-c", 'echo "$JAVA_HOME ${PATH%%:*}"'], root, {})
            self.assertEqual(f"{home} {home}/bin\n", (root / "build.log").read_text())
            (root / ".sdkmanrc").write_text("java=25.0.5.1+2-tem\n")
            with self.assertRaisesRegex(ValueError, "install SDKMAN"):
                run(["true"], root, {})

    def test_gh_required_before_any_lookup(self):
        self.addCleanup(gh_client.authenticate.cache_clear)
        for mode in ("scan", "verify", "run"):
            for error in (FileNotFoundError(), subprocess.CalledProcessError(1, "gh")):
                with patch.object(subprocess, "run", side_effect=error) as command, \
                        patch.object(update, "plan") as plan, self.assertRaises(gh_client.GitHubAuthRequired):
                    update.workflow(mode, {"gate": {"type": "github"}, "base": "main"}, None, Path("."), {})
                self.assertEqual(command.call_args.args[0][:3], ["gh", "auth", "status"])
                plan.assert_not_called()
        with self.assertRaisesRegex(ValueError, "unsupported registry"):
            registry.request("https://api.github.com/repos/actions/checkout/releases")

    def test_no_anonymous_fallback_after_gh_failure(self):
        with patch.object(gh_client, "authenticate"), \
                patch.object(subprocess, "check_output", side_effect=subprocess.CalledProcessError(1, "gh")) as cmd, \
                patch.object(registry, "request") as http, self.assertRaises(gh_client.GitHubRequestFailed):
            registry.gradle_release()
        self.assertEqual(cmd.call_args.args[0], ["gh", "api", "--hostname", "github.com",
                                                 "repos/gradle/gradle/releases/latest"])
        http.assert_not_called()

    def test_git_transport_requires_gh_before_contacting_remote(self):
        with patch.object(gh_client, "call", return_value=b"") as gh, \
                patch.object(subprocess, "run") as git, self.assertRaises(gh_client.GitHubAuthRequired):
            gh_client.transport("owner/project", "fetch", "main")
        self.assertEqual(gh.call_args.args[:2], ("auth", "token"))
        git.assert_not_called()

    def test_action_release_and_movable_tag_have_independent_clocks(self):
        rows = [dict(tag_name="v" + version, published_at=registry.utc(date), draft=False,
                     prerelease=False, immutable=False, html_url="https://example.org")
                for version, date in [("1.9.0", 3), ("1.10.0", 50)]]
        repo = "owner/tools"
        line = "      - uses: owner/tools/setup@v1.8.0"
        refs = {}

        def lookup(now, sha):
            item, = pins.workflow("ci.yml", line, {"actions": [repo]})
            tag = {"object": dict(type="tag", sha="d" * 40)}
            commit = {"object": dict(type="commit", sha=sha * 40)}
            with patch.object(pins, "api", side_effect=map(json.dumps, [rows, tag, commit])), \
                    patch.object(registry.time, "time", return_value=now):
                return registry.decide(item, now - 100, {}, refs)

        self.assertEqual("cooling", lookup(200, "a")["status"])
        self.assertEqual("cooling", lookup(300, "b")["status"])
        item = lookup(400, "b")
        self.assertEqual("ready", item["status"])
        updated = pins.change(line, item)
        self.assertEqual(updated, "      - uses: owner/tools/setup@" + "b" * 40 + " # v1.10.0")
        line = updated
        self.assertEqual("unknown", lookup(600, "c")["status"])

    def test_new_digest_on_same_version_must_cool(self):
        old, new = "sha256:" + "1" * 64, "sha256:" + "2" * 64
        text = '// PostgreSQL 18.7-bookworm;\n"postgres@' + old + '"'
        item = pins.image("test.java", text, dict(name="postgres", suffix="-bookworm", digestOnly=True))
        rows = [{"results": [{"name": "18.6-bookworm"}], "next": "page2"},
                {"results": [{"name": "18.7-bookworm"}, {"name": "19rc1-bookworm"}], "next": None},
                {"name": "18.7-bookworm", "digest": new, "tag_last_pushed": registry.utc(60)}]
        for cutoff, expected in [(59, "cooling"), (60, "ready")]:
            with patch.object(pins, "request", side_effect=map(json.dumps, rows)):
                self.assertEqual(expected, registry.decide(item, cutoff, {})["status"])
        self.assertEqual(text.replace(old, new), pins.change(text, item))

    def test_archive_updates_round_trip_and_java_security_patch_order(self):
        self.assertGreater(pins.version("25.0.5.1+2"), pins.version("25.0.5+8"))
        self.assertGreater(pins.version("25.0.6+1"), pins.version("25.0.5.1+2"))
        config = {"actions": ["oven-sh/setup-bun", "actions/setup-java"], "java": 25}
        text = '''      - uses: oven-sh/setup-bun@v2.2.0
        with:
          bun-version: "1.4.4"
      - uses: actions/setup-java@v6.2.0
        with:
          distribution: temurin
          java-version: "25.0.5+8"
'''
        for checksum, bun_v, java_v in [("a", "1.5.0", "25.0.5.1+2"), ("b", "1.6.0", "25.0.6+10")]:
            identity = "sha256:" + checksum * 64
            for row in pins.workflow("ci.yml", text, config):
                if row["kind"] == "tool":
                    text = pins.change(text, dict(row, latest=bun_v if row["name"] == "bun" else java_v,
                                                  identity=identity))
            tools = [row for row in pins.workflow("ci.yml", text, config) if row["kind"] == "tool"]
            self.assertEqual([bun_v, java_v], [row["current"] for row in tools])
            self.assertEqual([identity, identity], [row["pinned"] for row in tools])
            self.assertEqual(2, text.count("sha256sum --check"))
            self.assertEqual(2, text.count("gh release download"))
            self.assertEqual(2, text.count("GH_TOKEN: ${{ github.token }}"))
            self.assertIn("distribution: jdkfile", text)
        with self.assertRaises(ValueError):
            list(pins.workflow("ci.yml", text.replace("jdk-25.0.6", "jdk-25.0.4"), config))

    def test_temurin_latest_must_match_highest_stable_tag(self):
        tags = [{"name": "jdk-" + v} for v in ["25.0.5+8", "25.0.6+3-ea-beta", "25.0.5.1+2"]]
        release = {"tag_name": "jdk-25.0.5+8", "draft": False, "prerelease": False}
        with patch.object(pins, "api", side_effect=map(json.dumps, [tags, release])):
            with self.assertRaisesRegex(ValueError, "unconfirmed Temurin release"):
                pins.tool("java", "25")

    def test_highest_stable_only(self):
        metadata = {
            "versions": {v: {} for v in ["1.1.0", "1.9.0", "1.10.0", "2.0.0-rc.1"]},
            "time": {"1.9.0": registry.utc(10), "1.10.0": registry.utc(100)},
        }
        item = dict(kind="bun", id="bun:.:lib", name="lib", current="1.1.0")
        self.addCleanup(registry.npm.cache_clear)
        with patch.object(registry, "request", return_value=json.dumps(metadata)):
            self.assertEqual(registry.decide(item, 99, {})["status"], "cooling")
            self.assertEqual(item["latest"], "1.10.0")
            self.assertEqual(registry.decide(item, 100, {})["status"], "ready")
            self.assertEqual(registry.decide(item, 100, {"manual": {item["id"]: "cap"}})["status"], "audit")
        del metadata["time"]["1.10.0"]
        registry.npm.cache_clear()
        with patch.object(registry, "request", return_value=json.dumps(metadata)):
            self.assertEqual(registry.decide(item, 100, {})["status"], "unknown")

    def test_audit_after_distinct_misses(self):
        history = {}
        for version in ["1", "1", "2", "3"]:
            item = dict(id="lib", latest=version, status="cooling")
            history = registry.starvation(history, [item], 3)
            self.assertEqual(item["status"], "audit" if version == "3" else "cooling")
        self.assertFalse(registry.starvation(history, [dict(id="lib", status="ready")], 3))

    def test_transitive_age_and_immutable_bytes(self):
        key = ("g:n:2", "n-2.jar")
        with self.assertRaisesRegex(ValueError, "hash changed"):
            gradle.delta({key: "a"}, {key: "b"}, 100)
        with self.assertRaisesRegex(ValueError, "changed integrity"):
            bun.delta({"lib": ("lib", "2", "old")}, {"other/lib": ("lib", "2", "new")}, 100)
        row = {"published": registry.utc(101)}
        with patch.object(gradle, "artifact_date", return_value=row), \
                patch.object(bun, "npm_evidence", return_value=row):
            with self.assertRaisesRegex(ValueError, "cooling"):
                gradle.delta({("g:n:2", "n-2.pom"): "a"}, {key: "b"}, 100)
            with self.assertRaisesRegex(ValueError, "cooling"):
                bun.delta({}, {"parent/leaf": ("leaf", "2", "h")}, 100)

    def test_unsafe_edit(self):
        for before, after in [("return true", "return false"), ("api.go()", "api.go(1)"),
                              ('"a.old()"', '"a.next()"'), ("a.b()", "a.c()\nrun()")]:
            with self.assertRaises(ValueError):
                investigate.replacement(before, after)

    def test_ci_checks(self):
        required = ["Build/build"]
        job = dict(__typename="CheckRun", workflowName="Build", name="build",
                   status="COMPLETED", conclusion="SUCCESS")
        for checks in ([], [dict(job, name="other")], [job, dict(job, status="QUEUED")]):
            self.assertIsNone(github.verdict(dict(statusCheckRollup=checks), required))
        with self.assertRaises(ValueError):
            github.verdict(dict(statusCheckRollup=[dict(job, conclusion="SKIPPED")]), required)


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(chdir(self.root))
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), GIT_CONFIG_NOSYSTEM="1"))
        update.git("init", "-q", "-b", "main")
        update.git("config", "user.name", "Smoke")
        update.git("config", "user.email", "smoke@example.org")
        self.policy = dict(base="main", gate=dict(type="local", commands=[[sys.executable, "gate.py"]]),
                           groups=[["B", "C"]], investigator={"editable": ["src.kt"]})
        Path(update.SKILL).mkdir(parents=True)
        Path(update.SKILL, "update.py").touch()
        update.save(Path(update.POLICY), self.policy)
        Path("src.kt").write_text("lib.old()\n")
        Path("manifest").write_text("baseline")
        Path("gate.py").write_text(
            'from pathlib import Path\nassert Path("src.kt").read_text() == "lib.new()\\n"\n'
            'assert Path("manifest").read_text() == "A"\n')
        update.git("add", ".")
        update.git("commit", "-qm", "baseline")
        self.base = update.git("rev-parse", "HEAD")
        self.folder = self.root / ".git" / "trial"
        self.folder.mkdir()
        self.report = {}
        items = [dict(id=k, current="1", latest="2", published="past", status="ready") for k in "ABC"]
        self.items = items

        def resolve(root, active, *args):
            self.assertEqual((root / "src.kt").read_text(), "lib.old()\n")
            (root / "manifest").write_text("".join(i["id"] for i in active))
            return {"manifest"}

        self.enterContext(patch.object(update, "resolve", side_effect=resolve))

    def perform(self, responses):
        with patch.object(update, "plan", return_value=self.items) as plan:
            status = update.workflow("run", self.policy, self.folder.parent, self.folder, self.report)
            for response in responses:
                self.assertEqual(status, "investigation-required")
                self.assertEqual(update.git("worktree", "list").count("\n"), 0)
                status = update.workflow("run", self.policy, self.folder.parent, self.folder, self.report,
                                         response)
            plan.assert_called_once()
            return status

    def test_script_exits_for_native_investigation_then_consumes_one_response(self):
        # No model, session service or live registry. Exercise the real CLI handoff.
        state = self.root / ".git/dependency-update"
        folder = state / "sample"
        folder.mkdir(parents=True)
        report = dict(report="sample", mode="run")
        with patch.object(update, "plan", return_value=self.items[:1]), \
                redirect_stderr(io.StringIO()), progress.recording(folder, report):
            with patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(update.perform("run", state, folder, report), 2)
                result = json.loads(output.getvalue())
        pending = self.status()
        self.assertEqual(pending["status"], "investigation-required")
        self.assertEqual(result["request"], "sample:1")
        evidence = state / result["evidence"]
        self.assertIn("AssertionError", (evidence / "failure.txt").read_text())
        self.assertEqual((evidence / "source/src.kt").read_text(), "lib.old()\n")
        self.assertNotIn("AssertionError", json.dumps(pending))
        self.assertEqual(update.git("rev-parse", "HEAD"), self.base)

        def resume(request):
            return subprocess.run([sys.executable, "-B", str(Path(update.__file__).resolve()),
                                   "resume", request], capture_output=True, text=True, timeout=5,
                                  input=json.dumps(dict(action="exclude", id="A", reason="migration")))

        self.assertNotEqual(resume("sample:2").returncode, 0)
        self.assertEqual(self.status()["cursor"], pending["cursor"])
        done = resume(result["request"])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["status"], "excluded")
        final = self.status("--after", pending["cursor"])
        self.assertEqual(final["lastDecision"]["dependency"], "A")
        self.assertEqual(final["started"], pending["started"])
        self.assertNotEqual(resume(result["request"]).returncode, 0)

    def test_resolution_failure_redacts_evidence_and_forbids_fixes(self):
        with patch.object(update, "resolve", side_effect=ValueError("token=hidden")):
            with self.assertRaisesRegex(ValueError, "invalid or repeated fix"):
                self.perform([dict(action="fix", id="A", reason="rename", edits=[])])
        self.assertEqual(self.report["failure"], "resolution")
        self.assertNotIn("hidden", (self.folder / "1/evidence/failure.txt").read_text())

    def test_resume_rejects_advanced_base(self):
        self.assertEqual(self.perform([]), "investigation-required")
        update.git("commit", "--allow-empty", "-qm", "advance")
        with self.assertRaisesRegex(ValueError, "base advanced"):
            update.workflow("run", self.policy, self.folder.parent, self.folder, self.report,
                            dict(action="exclude", id="A", reason="migration"))

    def inventory(self, mode="inventory"):
        result = subprocess.run([sys.executable, "-B", str(Path(update.__file__).resolve()), mode],
                                text=True, capture_output=True)
        summary = json.loads(result.stdout)
        self.assertEqual(result.returncode, int(summary["status"] == "blocked"))
        return summary

    def status(self, *args, cwd=None):
        return json.loads(subprocess.check_output(
            [sys.executable, "-B", str(Path(update.__file__).resolve()), "status", *args],
            cwd=cwd, timeout=5))

    def test_live_status_across_worktrees_and_abrupt_stop(self):
        state = self.root / ".git/dependency-update"
        self.assertEqual(self.status()["status"], "no-record")
        self.assertFalse(state.exists())
        folder = state / "example"
        folder.mkdir(parents=True)
        with update.checkout(self.base) as tree:
            with redirect_stderr(io.StringIO()), progress.recording(folder, dict(mode="run", attempts=1)):
                progress.worktree(tree)
                first = self.status(cwd=tree)
                self.assertEqual(first["status"], "running")
                (folder / "1").mkdir()
                (folder / "1/build.log").write_text("sensitive build content")
                progress.event("local build gate", commandNumber=2)
                second = self.status("--after", first["cursor"])
                self.assertEqual([e["phase"] for e in second["events"]], ["local build gate"])
                self.assertEqual(second["worktree"], str(tree))
                self.assertGreater(second["build"]["bytes"], 0)
                self.assertNotIn("sensitive", json.dumps(second))
                quiet = progress.listen(state, second["cursor"], seconds=0)
                self.assertEqual(quiet["events"], [])
                self.assertEqual(quiet["status"], "running")
            self.assertEqual(self.status()["status"], "interrupted")

    def test_status_tracks_terminal_result_and_preserves_single_summary(self):
        result = self.inventory()
        snapshot = self.status()
        self.assertEqual(snapshot["status"], "inventory")
        self.assertEqual(snapshot["report"], result["report"])
        self.assertEqual(snapshot["pins"], result["pins"])
        self.assertEqual(self.inventory("verify")["status"], "blocked")
        blocked = self.status("--after", snapshot["cursor"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertNotEqual(blocked["report"], result["report"])
        self.assertIn("error", blocked)

    def test_offline_inventory_reports_unconfigured_sources_even_without_candidates(self):
        Path("pkg").mkdir()
        Path("pkg/package.json").write_text("{}")
        Path(".github/workflows").mkdir(parents=True)
        Path(".github/workflows/extra.yml").touch()
        Path("uv.lock").touch()
        Path("custom.lock").touch()
        Path(update.SKILL, "guard.gradle").touch()
        Path(".sdkmanrc").touch()
        Path("Dockerfile").write_text("FROM alpine:3.20\nRUN apk add git\n")
        Path("install.sh").write_text("curl https://secret@example.org/package\n")
        Path(".gitignore").write_text("ignored/\n")
        Path("ignored").mkdir()
        Path("ignored/go.mod").touch()
        result = self.inventory()
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual({g["path"] for g in result["extensionsNeeded"]},
                         {"pkg/package.json", ".github/workflows/extra.yml", "uv.lock", "custom.lock",
                          ".sdkmanrc", "Dockerfile", "install.sh"})
        self.assertEqual(result["status"], "inventory")
        self.assertEqual(self.inventory("scan")["status"], "blocked")

    def test_playwright_acceptance_requires_pin_and_matching_install(self):
        path = "build.gradle.kts"
        build = '''testImplementation("com.microsoft.playwright:playwright:1.65.0")
    classpath = sourceSets.test.get().runtimeClasspath
    mainClass.set("com.microsoft.playwright.CLI")
    args("install", "--only-shell", "chromium")
'''
        config = dict(files=[path])

        def inspect(text):
            Path(path).write_text(text)
            report = {}
            sources.inspect(Path.cwd(), [path], dict(gradle=config), report)
            return report

        def check_gap(text):
            result = inspect(text)
            self.assertNotIn("acceptedSources", result)
            self.assertIn("Playwright browser download", [g["source"] for g in result["extensionsNeeded"]])

        result = inspect(build)
        self.assertNotIn("extensionsNeeded", result)
        self.assertEqual(result["acceptedSources"][0]["line"], 3)
        check_gap(build.replace(":1.65.0", ""))
        check_gap(build.replace("chromium", "firefox"))
        check_gap(build.replace("runtimeClasspath", "compileClasspath"))
        mixed = inspect(build + 'mainClass.set("com.microsoft.playwright.CLI")\nargs("install")\n')
        self.assertEqual([5], [gap["line"] for gap in mixed["extensionsNeeded"]])

    def test_sdkman_trust_is_limited_to_the_exact_ci_install(self):
        path = ".github/workflows/ci.yml"
        Path(path).parent.mkdir(parents=True)
        command = "curl -fsSL 'https://get.sdkman.io?ci=true' | bash"
        Path(path).write_text(f"run: |\n  {command}\n  {command} && echo extra\n"
                              "  curl -fsSL 'https://example.org' | bash\n")
        Path("install.sh").write_text(command + "\n")
        report = {}
        sources.inspect(Path.cwd(), [path, "install.sh"], dict(delivery=dict(workflows=[path])), report)
        self.assertEqual([g["line"] for g in report["acceptedSources"]], [2])
        self.assertEqual([(g["path"], g["line"]) for g in report["extensionsNeeded"]],
                         [(path, 3), (path, 4), ("install.sh", 1)])

    def test_runner_inventory_separates_os_lines_from_aliases_and_expressions(self):
        path = ".github/workflows/ci.yml"
        Path(path).parent.mkdir(parents=True)
        Path(path).write_text("""jobs:
  build:
    runs-on: "ubuntu-26.04" # formerly ubuntu-latest
  test:
    runs-on: 'macos-latest-large'
  cross:
    runs-on: ${{ matrix.private_label }}
  arm:
    runs-on: ubuntu-24.04-arm
  internal:
    runs-on: self-hosted
""")
        self.policy["delivery"] = dict(workflows=[path])
        update.save(Path(update.POLICY), self.policy)
        result = self.inventory()
        self.assertEqual(result["runnerLabels"], [
            dict(path=path, line=3, label="ubuntu-26.04"),
            dict(path=path, line=9, label="ubuntu-24.04-arm")])
        self.assertEqual(result["extensionsNeeded"], [
            dict(path=path, line=5, source="floating CI runner"),
            dict(path=path, line=7, source="unrecognized CI runner selector")])
        self.assertNotIn("private_label", json.dumps(result))

    def test_new_stage_in_configured_dockerfile_visible_on_no_updates(self):
        image = "base:1.0.0@sha256:" + "a" * 64
        Path("Dockerfile").write_text(f"FROM {image} AS build\nFROM build\nFROM extra:2\n")
        self.policy.update(delivery=dict(images=[dict(name="base", path="Dockerfile")]), groups=[])
        update.save(Path(update.POLICY), self.policy)
        update.git("add", ".")
        update.git("commit", "-qm", "add image")
        with patch.object(update, "decide", side_effect=lambda item, *_: item.update(status="current")):
            status = update.workflow("verify", self.policy, self.folder.parent, self.folder, self.report)
        self.assertEqual(status, "no-updates")
        self.assertEqual([g["line"] for g in self.report["extensionsNeeded"]], [3])

    def test_sdkman_inventory_and_image_alignment(self):
        Path(".sdkmanrc").write_text("java=25.0.4-tem\nmaven=3.9.9\n")
        Path("Dockerfile").write_text("FROM eclipse-temurin:25.0.4_7-jre@sha256:" + "a" * 64 + "\n")
        policy = dict(gate=self.policy["gate"],
                      delivery=dict(sdkman=True, images=[dict(name="eclipse-temurin", path="Dockerfile",
                                                              suffix="-jre")]),
                      groups=[["tool:java", "image:eclipse-temurin-jre"]])
        for image, expected in [("25.0.5+8", "ready"), ("25.0.5+7", "audit")]:
            report = {}
            with patch.object(pins, "sdkman_release", return_value=dict(
                    latest="25.0.5.0+8-tem", alignment="25.0.5+8", published=registry.utc(5))), \
                    patch.object(pins, "docker", return_value=dict(latest=image, published=registry.utc(5))):
                items = update.plan(Path.cwd(), policy, 10, self.folder / "history.json", report)
            self.assertEqual([expected, expected], [i["status"] for i in items])
            self.assertEqual([2], [gap["line"] for gap in report["extensionsNeeded"]])

    def test_missing_evidence_is_reported_without_exposing_registry_errors(self):
        Path("Dockerfile").write_text("FROM base:1.0.0@sha256:" + "a" * 64 + "\n")
        self.policy.update(delivery=dict(images=[dict(name="base", path="Dockerfile")]), groups=[])
        with patch.object(pins, "discover", side_effect=ValueError("secret")):
            update.workflow("scan", self.policy, self.folder.parent, self.folder, self.report)
        self.assertEqual(self.report["unknownSources"], ["image:base"])
        self.assertNotIn("secret", json.dumps(self.report))

    def test_bad_configured_source_blocks_with_location_and_without_leaking_spec(self):
        Path("package.json").write_text(json.dumps(dict(dependencies={"pkg": "git+https://secret@example.org"})))
        Path("bun.lock").write_text(json.dumps(dict(lockfileVersion=1, workspaces={"": {}}, packages={})))
        update.save(Path(update.POLICY), dict(self.policy, bun=["."]))
        result = self.inventory("scan")
        self.assertEqual(result["status"], "blocked")
        self.assertIn("package.json", {g["path"] for g in result["extensionsNeeded"]})
        self.assertNotIn("secret", json.dumps(result))

    def test_fix_exclude_rebuild_and_fast_forward(self):
        edit = dict(path="src.kt", before="lib.old()", after="lib.new()")
        self.assertEqual("merged", self.perform([
            dict(action="fix", id="A", reason="rename", edits=[edit]),
            dict(action="exclude", id="C", reason="major migration")]))
        self.assertEqual(self.report["attempts"], 3)
        self.assertEqual(set(self.report["exclusions"]), {"B", "C"})
        self.assertEqual(update.git("rev-parse", "HEAD^"), self.base)
        self.assertEqual(Path("manifest").read_text(), "A")
        self.assertEqual(Path("src.kt").read_text(), "lib.new()\n")
        self.assertFalse(update.git("status", "--porcelain"))

    def test_all_excluded(self):
        self.assertEqual("excluded", self.perform([
            dict(action="exclude", id=k, reason="migration") for k in "AB"]))
        self.assertEqual(update.git("rev-parse", "HEAD"), self.base)
        self.assertEqual(update.git("worktree", "list").count("\n"), 0)

    def test_unattributed_failure_stops(self):
        with self.assertRaisesRegex(ValueError, "needs review"):
            self.perform([dict(action="stop", reason="infrastructure")])
        self.assertEqual(update.git("rev-parse", "HEAD"), self.base)

    def test_github_retries_append_to_same_branch(self):
        # Exercise real fetch, commit-tree and push against a disposable bare origin.
        origin = self.root / ".git/origin.git"
        update.git("init", "--bare", str(origin))
        update.git("remote", "add", "origin", str(origin))
        update.git("push", "origin", "main")
        self.policy["gate"] = dict(type="github", repo="test/example", required=["Build/build"])
        heads = []

        class LocalPR:
            url = "synthetic"

            def __init__(self, repo, branch, *args):
                self.branch = branch

            def check_open(self):
                return None

            def publish(self, head, previous, body):
                update.git("push", "origin", f"{head}:refs/heads/{self.branch}")
                heads.append(head)

            def wait(self, head, folder):
                (folder / "build.log").write_text("compiler error")
                return len(heads) == 2

            def view(self, head):
                if head != heads[-1]:
                    raise ValueError("wrong PR head")

            def merge(self, head):
                return head

        def fetch_local(repo, base, run):
            update.git("fetch", "--no-tags", "origin", "refs/heads/" + base)

        events = io.StringIO()
        with patch.object(update, "PullRequest", LocalPR), patch.object(gh_client, "authenticate"), \
                patch.object(update, "fetch", fetch_local), redirect_stderr(events), \
                progress.recording(self.folder, self.report):
            self.assertEqual("merged", self.perform([
                dict(action="exclude", id="B", reason="incompatible")]))
            status = progress.snapshot(self.folder.parent)
            self.assertEqual(status["head"], heads[1])
            self.assertEqual(status["attempt"], 2)
            self.assertEqual(status["lastDecision"]["dependency"], "B")
            self.assertEqual(status["lastDecision"]["attempt"], 1)
            self.assertEqual(status["excludedIds"], ["B", "C"])
        phases = [json.loads(line)["phase"] for line in events.getvalue().splitlines()]
        self.assertLess(phases.index("prepare investigation evidence"), phases.index("investigation complete"))
        self.assertLess(phases.index("investigation complete"), phases.index("exclude incompatible group"))
        self.assertEqual(phases.count("publish candidate"), 2)
        self.assertEqual(len(heads), 2)
        self.assertEqual(update.git("rev-parse", heads[1] + "^"), heads[0])
        self.assertEqual(update.git("show", heads[0] + ":manifest"), "ABC")
        self.assertEqual(update.git("show", heads[1] + ":manifest"), "A")
        self.assertEqual(update.git("rev-parse", "HEAD"), self.base)

    def test_pull_request(self):
        repo = "sample/project"
        branch = "chore/deps-test"
        url = "https://github.com/" + repo
        job = dict(__typename="CheckRun", workflowName="Build", name="build",
                   status="COMPLETED", conclusion="FAILURE", detailsUrl=url + "/actions/runs/7/job/1")
        view = dict(headRefName=branch, headRefOid="head", baseRefName="main", baseRefOid=self.base,
                    isCrossRepository=False, isDraft=False, state="OPEN", statusCheckRollup=[job],
                    reviewDecision="", mergeStateStatus="CLEAN", number=9)
        merged = []

        def remote(args):
            if args[:3] == ["git", "remote", "get-url"]:
                return url
            if args[:3] == ["gh", "pr", "view"]:
                return json.dumps(view)
            if args[:3] == ["gh", "run", "view"]:
                return "compiler error"
            if args[:3] == ["gh", "api", "--method"]:
                self.assertIn("sha=head", args)
                merged.append(args)
                return json.dumps(dict(merged=True, sha="squashed"))
            self.assertEqual(args[-1], "repos/sample/project/actions/runs/7")
            return json.dumps(dict(event="pull_request", head_sha="head"))

        pr = github.PullRequest(repo, branch, "main", self.base, dict(required=["Build/build"]), remote)
        pr.url = url + "/pull/9"
        with redirect_stderr(io.StringIO()), progress.recording(self.folder, self.report):
            self.assertFalse(pr.wait("head", self.folder))
            status = progress.snapshot(self.folder.parent)
            ci = status["events"][-2]
            self.assertEqual(ci["checks"], [dict(name="Build/build", state="FAILURE", run="7")])
            self.assertEqual(ci["missing"], [])
            self.assertIn("deadline", ci)
            self.assertEqual(status["phase"], "verify failed CI run and collect logs")
            self.assertNotIn("compiler error", json.dumps(status))
        self.assertIn("compiler error", (self.folder / "build.log").read_text())
        job["conclusion"] = "SUCCESS"
        for field, value in [("baseRefOid", "other"), ("headRefOid", "other"),
                             ("reviewDecision", "CHANGES_REQUESTED"), ("mergeStateStatus", "BLOCKED")]:
            with patch.dict(view, {field: value}), self.assertRaises(ValueError):
                pr.merge("head")
        self.assertFalse(merged)
        self.assertEqual(pr.merge("head"), "squashed")


if __name__ == "__main__":
    unittest.main()
