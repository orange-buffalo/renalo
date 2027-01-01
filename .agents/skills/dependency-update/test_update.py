"""Offline behavioral checks. All Git writes go to disposable repositories."""
from contextlib import chdir, redirect_stderr, redirect_stdout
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
import jdk
import pins
import progress
import registry
import sources
import update


class Gates(unittest.TestCase):
    def test_bun_text_lock_versions_preserve_integrity_and_reject_other_sources(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "package.json").write_text('{"dependencies":{"sample":"^1.0.0"}}')
        lock = root / "bun.lock"
        data = dict(lockfileVersion=1, workspaces={"": {}},
                    packages={"sample": ["sample@1.0.1", "", {}, "sha512-original"]})
        lock.write_text(json.dumps(data))
        original = bun.lock(root)
        data.update(lockfileVersion=2, configVersion=1)
        lock.write_text(json.dumps(data))
        self.assertEqual(bun.lock(root), original)
        self.assertEqual(next(bun.scan(root, "."))["current"], "1.0.1")
        data["packages"]["sample"][3] = "sha512-changed"
        lock.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "changed integrity"):
            bun.delta(original, bun.lock(root), 100)
        for extra in [dict(lockfileVersion=3), dict(lockfileVersion=True),
                      dict(workspaces={"": {}, "sub": {}}),
                      dict(packages={"sample": ["sample@1.0.1", "file:local", {}, "sha512-local"]})]:
            lock.write_text(json.dumps(data | extra))
            with self.assertRaises(ValueError):
                bun.lock(root)

    def test_ubuntu_pins_follow_released_lts_not_development_registry_tags(self):
        digest = "sha256:" + "a" * 64
        item = pins.image("Dockerfile", "FROM ubuntu:24.04@" + digest, {"name": "ubuntu"})
        releases = (b"Version: 24.04.5 LTS\nSupported: 1\n\nVersion: 26.04.1 LTS\nSupported: 1\n\n"
                    b"Version: 26.10\nSupported: 1\n\nVersion: 28.04 LTS\nSupported: 0\n")
        tag = dict(name="26.04", digest="sha256:" + "b" * 64, tag_last_pushed=registry.utc(1))
        with patch.object(pins, "request", side_effect=[releases, json.dumps(tag)]) as request:
            result = registry.decide(item.copy(), 100, {})
            self.assertEqual((result["latest"], result["identity"], result["status"]),
                             ("26.04", tag["digest"], "audit"))
            request.assert_called_with(pins.HUB + "/library/ubuntu/tags/26.04")
        with patch.object(pins, "request", return_value=b"Version: 27.04\nSupported: 0\n"):
            self.assertEqual(registry.decide(item.copy(), 100, {})["status"], "unknown")
        tag["name"] = "24.04"
        with patch.object(pins, "request", side_effect=[releases.split(b"\n\n")[0], json.dumps(tag)]):
            self.assertEqual(registry.decide(item.copy(), 0, {})["status"], "cooling")
        with self.assertRaises(ValueError):
            pins.image("Dockerfile", "FROM ubuntu:24.4@" + digest, {"name": "ubuntu"})

    def test_gradle_dsl_pins_and_repeated_test_coordinates_round_trip(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = dict(files=["settings.gradle.kts", "build.gradle.kts"])
        (root / "settings.gradle.kts").write_text('id("example.plugin") version ("1.0")\n')
        props = root / "gradle.properties"
        props.write_text("micronautVersion=4.1.0\nother=4.1.0\n")
        build = root / "build.gradle.kts"
        text = '''kotlin("plugin.allopen") version "2.0.1"
val micronautVersion: String by project
micronaut {
    version.set(micronautVersion)
}
testImplementation("org.example:common:1.0")
testImplementation("org.example:extra:1.1")
e2eTestImplementation("org.example:common:1.0")
ktlint {
    version.set("1.3.0")
}
'''
        build.write_text(text)
        items = list(gradle.scan(root, config))
        self.assertEqual(len(items), 6)
        self.assertEqual({i["name"] for i in items}, {
            "example.plugin:example.plugin.gradle.plugin",
            "org.jetbrains.kotlin.plugin.allopen:org.jetbrains.kotlin.plugin.allopen.gradle.plugin",
            "io.micronaut.platform:micronaut-platform", "com.pinterest.ktlint:ktlint-cli",
            "org.example:common", "org.example:extra"})
        files = gradle.edit_pins(root, [dict(i, latest="10.20.30") for i in items])
        self.assertEqual(set(config["files"] + ["gradle.properties"]), files)
        self.assertEqual([i["current"] for i in gradle.scan(root, config)], ["10.20.30"] * 6)
        self.assertEqual(build.read_text().count("common:10.20.30"), 2)
        self.assertIn("other=4.1.0", props.read_text())
        for bad in [text.replace("common:1.0", "common:1.1", 1),
                    text.replace('"2.0.1"', 'project.kotlinVersion'),
                    text.replace('"1.3.0"', 'project.lintVersion'),
                    text.replace('"1.3.0"', '"1.4.0-rc.1"'),
                    text.replace("version.set(micronautVersion)", "version.set(other)")]:
            build.write_text(bad)
            with self.assertRaises(ValueError):
                list(gradle.scan(root, config))
        build.write_text(text)
        props.write_text("micronautVersion=4.1.0\nmicronautVersion = 4.2.0\n")
        with self.assertRaises(ValueError):
            list(gradle.scan(root, config))

    def test_docker_large_registry_uses_exact_hub_digest_and_date(self):
        tags = ["1.0-" + str(n) for n in range(1200)] + ["9.9", "12.1", "13", "13.1-rc", "14.0-alpine"]
        tag = dict(name="12.1", digest="sha256:" + "f" * 64, tag_last_pushed=registry.utc(30))
        item = dict(kind="image", id="image:postgres", name="postgres", suffix="", current="9.9")
        with patch.object(pins.http.client, "HTTPSConnection") as connect, \
                patch.object(pins, "request", return_value=json.dumps(tag)) as request:
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = None
            response.read.side_effect = [b'{"token":"temporary"}', json.dumps(dict(name="library/postgres", tags=tags))]
            result = registry.decide(item.copy(), 29, {})
            self.assertEqual((result["latest"], result["identity"], result["status"]), ("12.1", tag["digest"], "cooling"))
            request.assert_called_once_with(pins.HUB + "/library/postgres/tags/12.1")
            self.assertNotIn("temporary", json.dumps(result))
            response.getheader.side_effect = [None, '<next>; rel="next"']
            response.read.side_effect = [b'{"token":"temporary"}']
            self.assertEqual(registry.decide(item.copy(), 31, {})["status"], "unknown")
            self.assertEqual(request.call_count, 1)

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
        for tool in ("java", "javac"):
            (home / "bin" / tool).touch(mode=0o755)
        init = root / "bin/sdkman-init.sh"
        init.parent.mkdir()
        init.write_text('''sdk() {
    [[ "$*" == "install java 25.0.5.1+2-tem" && ! -e .sdkmanrc && -z "$GH_TOKEN" ]] || return 1
    read answer
    [[ "$answer" == n ]] || return 1
    local bin="$SDKMAN_CANDIDATES_DIR/java/$3/bin"
    mkdir -p "$bin"
    touch "$bin/java" "$bin/javac"
    chmod +x "$bin/java" "$bin/javac"
}
''')
        with patch.dict(os.environ, SDKMAN_DIR=str(root), SDKMAN_CANDIDATES_DIR=str(root), GH_TOKEN="secret"):
            run = update.builder(root, root, root)
            run(["sh", "-c", 'echo "$JAVA_HOME ${PATH%%:*}"'], root, {})
            self.assertEqual(f"{home} {home}/bin\n", (root / "build.log").read_text())
            (root / ".sdkmanrc").write_text("java=25.0.5.1+2-tem\n")
            run(["sh", "-c", 'echo "$JAVA_HOME"'], root, {})
            self.assertEqual(str(root / "java/25.0.5.1+2-tem"), (root / "build.log").read_text().splitlines()[-1])
            init.write_text("sdk() { return 0; }\n")
            (root / ".sdkmanrc").write_text("java=25.0.6-tem\n")
            with self.assertRaises(jdk.ProvisioningError):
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

    def test_first_party_release_skips_both_clocks_only_after_verification(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        path = root / "ci.yml"
        repo = "owner/tools"
        config = {"actions": [repo], "workflows": [path.name], "firstPartyActions": {repo: 15}}
        path.write_text(f"      - uses: {repo}/setup@{'a' * 40} # v1.0.0\n")
        rows = [dict(tag_name="v1.1.0", published_at=registry.utc(199), draft=False,
                     prerelease=False, immutable=False, html_url="https://example.org")]

        def lookup(owner=15, name=repo, fork=False, sha="b"):
            item, = pins.scan(root, config)
            tag = {"object": dict(type="commit", sha=sha * 40)}
            metadata = dict(full_name=name, owner=dict(id=owner), fork=fork)
            with patch.object(pins, "api", side_effect=map(json.dumps, [rows, tag, metadata])), \
                    patch.object(registry.time, "time", return_value=200):
                return registry.decide(item, 100, {"delivery": config}, {})

        for row in (lookup(owner=16), lookup(name="other/tools"), lookup(fork=True)):
            self.assertEqual("unknown", row["status"])
        ready = lookup()
        self.assertEqual("ready", ready["status"])
        external = dict(config, firstPartyActions={})
        with self.assertRaisesRegex(ValueError, "unverified"):
            pins.apply(root, [ready], external, 100)
        pins.apply(root, [ready], config, 100)
        self.assertEqual("current", lookup()["status"])
        self.assertEqual("unknown", lookup(sha="c")["status"])
        path.write_text(f"      - uses: {repo}/setup@{'a' * 40} # v1.0.0\n")
        config.pop("firstPartyActions")
        self.assertEqual("cooling", lookup()["status"])

    def test_shared_setup_keeps_tool_pins_and_updates_only_the_verified_pair(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root / ".sdkmanrc").write_text("java=25.0.5+8-tem\n")
        path = root / "ci.yml"
        config = {"actions": [pins.CI_ACTIONS], "workflows": [path.name], "sdkman": True,
                  "firstPartyActions": {pins.CI_ACTIONS: 15}}
        java = f"      - uses: {pins.SHARED_JAVA}@{'a' * 40} # v1.0.0\n"
        bun = (f"      - uses: {pins.SHARED_BUN}@{'a' * 40} # v1.0.0\n"
               '        with:\n          bun-version: "1.5.0"\n'
               f'          bun-sha256: "{"b" * 64}"\n')

        def scan(text, **override):
            path.write_text(text)
            return {i["id"]: i for i in pins.scan(root, dict(config, **override))}

        self.assertEqual({"tool:java", "action:" + pins.SHARED_JAVA}, scan(java).keys())
        self.assertEqual({"tool:bun", "action:" + pins.SHARED_BUN}, scan(bun, sdkman=False).keys())
        for text in (java + bun, bun.replace("- uses:", "- name: Setup Bun\n        uses:") + java):
            rows = scan(text)
            self.assertEqual("25.0.5+8-tem", rows["tool:java"]["current"])
            item = rows["tool:bun"]
            release = dict(latest="1.6.0", identity="sha256:" + "c" * 64, published=registry.utc(199))
            with patch.object(pins, "discover", return_value=release):
                self.assertEqual("cooling", registry.decide(item, 100, {"delivery": config})["status"])
                self.assertEqual("ready", registry.decide(item, 200, {"delivery": config})["status"])
            with self.assertRaisesRegex(ValueError, "stale"):
                pins.change(text.replace("b" * 64, "d" * 64), item)
            pins.apply(root, [item], config, 200)
            self.assertEqual(text.replace("b" * 64, "c" * 64).replace("1.5.0", "1.6.0"), path.read_text())
        for text in (bun + bun, bun.split("          bun-sha256")[0], bun.replace("b" * 64, "x"),
                     bun.replace("        with:", "      - run: other\n        with:"),
                     bun + '          bun-version: "1.2.3"\n', java + bun.replace("v1.0.0", "v1.0.1"),
                     java + bun.replace("a" * 40, "d" * 40)):
            with self.assertRaises(ValueError):
                scan(text)
        with self.assertRaisesRegex(ValueError, "sdkman"):
            scan(java, sdkman=False)

    def test_new_digest_on_same_version_must_cool(self):
        old, new = "sha256:" + "1" * 64, "sha256:" + "2" * 64
        text = '// PostgreSQL 18.7-bookworm;\n"postgres@' + old + '"'
        item = pins.image("test.java", text, dict(name="postgres", suffix="-bookworm", digestOnly=True))
        rows = [{"token": "temporary"}, {"name": "library/postgres",
                "tags": ["18.6-bookworm", "18.7-bookworm", "19rc1-bookworm", "19.1-alpine"]}]
        tag = {"name": "18.7-bookworm", "digest": new, "tag_last_pushed": registry.utc(60)}
        for cutoff, expected in [(59, "cooling"), (60, "ready")]:
            with patch.object(pins, "registry_json", side_effect=rows), \
                    patch.object(pins, "request", return_value=json.dumps(tag)):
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

    def test_adopt_workflow_and_shared_image_before_configuring_a_build_gate(self):
        workflow = ".github/workflows/check.yml"
        paths = [workflow, "compose.yml"]
        Path(workflow).parent.mkdir(parents=True)
        Path(workflow).write_text("- uses: actions/checkout@v7\nimage: postgres:17\n")
        Path("compose.yml").write_text("image: postgres:17\n")
        Path(update.POLICY).unlink()
        gaps = self.inventory()
        self.assertEqual(["complete-coverage"], gaps["followUps"])
        self.assertEqual(gaps["notice"], self.status()["notice"])
        self.assertTrue({"missing dependency policy", "GitHub Actions", "unmanaged image",
                         "unconfigured or unsupported action"} <= {g["source"] for g in gaps["extensionsNeeded"]})
        image = "image: postgres:17.1@sha256:" + "b" * 64 + "\n"
        Path(workflow).write_text("- uses: actions/checkout@v7.0.0\n" + image)
        Path("compose.yml").write_text(image)
        delivery = dict(workflows=[workflow], actions=["actions/checkout"],
                        images=[dict(name="postgres", path=path, reviewMajor=True) for path in paths])
        policy = dict(base="main", gate=dict(type="inventory-only"), delivery=delivery)
        update.save(Path(update.POLICY), policy)
        self.assertNotIn("followUps", self.inventory())
        with patch.object(gh_client, "authenticate"), patch.object(pins, "discover", side_effect=[
                dict(latest="7.0.1", identity="a" * 40, published=registry.utc(1)),
                dict(latest="17.2", identity="sha256:" + "c" * 64, published=registry.utc(1))]):
            self.assertEqual("scanned", update.workflow("scan", policy, self.folder.parent, self.folder, self.report))
        self.assertEqual({"ready": 2}, self.report["counts"])
        for mode in ("verify", "run"):
            result = self.inventory(mode)
            self.assertEqual("blocked", result["status"])
            self.assertIn("build gate", result["diagnostic"])
            self.assertNotIn("followUps", result)
        items = json.loads((self.folder / "plan.json").read_text())
        self.assertEqual(set(paths), pins.apply(Path.cwd(), items, delivery, 10))
        for path in paths:
            self.assertIn("postgres:17.2@sha256:" + "c" * 64, Path(path).read_text())
        Path("compose.yml").write_text(image)
        with self.assertRaisesRegex(ValueError, "inconsistent image"):
            list(pins.scan(Path.cwd(), delivery))

    def test_same_project_userscript_requires_exact_commit_and_matching_blob(self):
        Path("engine.js").write_text("let version = 1;\n")
        update.git("add", "engine.js")
        update.git("commit", "-qm", "script")
        sha = update.git("rev-parse", "HEAD")
        self.policy["gate"]["repo"] = "example/scripts"
        update.save(Path(update.POLICY), self.policy)
        url = f"https://raw.githubusercontent.com/example/scripts/{sha}/engine.js"
        wrapper = Path("wrapper.user.js")
        wrapper.write_text(f"// ==UserScript==\n// @require  {url}\n// ==/UserScript==\n// @require ignored\n")
        result = self.inventory()
        self.assertEqual([s["line"] for s in result["checkedSources"]], [2])
        self.assertNotIn("followUps", result)
        for bad in (url.replace(sha, "main"), url.replace("example/", "other/"), "https://example.org/secret"):
            wrapper.write_text(f"// ==UserScript==\n// @require {bad}\n")
            result = self.inventory()
            self.assertNotIn(bad, json.dumps(result))
            self.assertEqual(result["followUps"], ["complete-coverage"])
        wrapper.write_text(f"// ==UserScript==\n// @require {url}\n")
        Path("engine.js").write_text("let version = 2;\n")
        self.assertEqual(self.inventory()["extensionsNeeded"][0]["line"], 2)

    def test_jdbc_checks_installed_tag_even_when_latest_is_newer(self):
        digest = "sha256:" + "a" * 64
        Path("compose.yml").write_text("image: postgres:17.2@" + digest + "\n")
        selector = Path("test.yml")
        selector.write_text("url: jdbc:tc:postgresql:17.2:///test\n")
        self.policy.update(delivery=dict(images=[dict(name="postgres", path="compose.yml")],
                                         postgresJdbc=["test.yml"]), groups=[])
        update.save(Path(update.POLICY), self.policy)
        self.assertEqual(self.inventory()["checkedSources"][0]["tag"], "17.2")
        for value, status in ((digest, "audit"), ("sha256:" + "c" * 64, "audit"), (None, "unknown")):
            report = {}
            with patch.object(pins, "docker", return_value=dict(latest="17.3", published=registry.utc(1))), \
                    patch.object(pins, "hub_tag", return_value=dict(identity=value, published=registry.utc(1)),
                                 side_effect=None if value else ValueError("private")) as lookup:
                items = update.plan(self.root, self.policy, 10, self.folder / "history.json", report)
            lookup.assert_called_once_with("library/postgres", "17.2")
            self.assertEqual(items[0]["status"], status)
            self.assertEqual("unknownSources" in report, not value)
            self.assertNotIn("private", json.dumps(report))
            if value:
                self.assertIn("together" if value == digest else "digest", items[0]["reason"])
        selector.write_text("url: jdbc:tc:postgresql:16.1:///test\n")
        self.assertEqual(self.inventory()["followUps"], ["complete-coverage"])
        selector.write_text("url: jdbc:tc:postgresql:17.2:///db?TC_INITSCRIPT=private.sql\n")
        self.assertNotIn("private.sql", json.dumps(self.inventory()))

    def test_module_only_helper_coverage_and_drift(self):
        build = "build.gradle.kts"
        modules = ('testImplementation("org.testcontainers:testcontainers-mysql:2.0.1")\n'
                   'testImplementation("org.testcontainers:testcontainers-junit-jupiter:2.0.1")\n')
        policy = dict(gradle=dict(files=[build]))

        def inspect(text=modules):
            Path(build).write_text(text)
            report = {}
            sources.inspect(self.root, [build], policy, report)
            return report

        gap, = inspect()["extensionsNeeded"]
        self.assertEqual((gap["source"], gap["line"]), ("testcontainers-helpers", 1))
        refs = [ref + "@sha256:" + "a" * 64 for ref in
                ("testcontainers/ryuk:0.14.0", "alpine:3.17")]
        helpers = dict(version="2.0.1", images=refs)
        policy["delivery"] = dict(testcontainers=helpers)
        helpers["selectors"] = inspect()["selectorReview"][0]["fingerprint"]
        current = inspect()
        self.assertNotIn("extensionsNeeded", current)
        self.assertNotIn("selectorReview", current)
        self.assertEqual([s["line"] for s in current["checkedSources"]], [1, 2])
        self.assertIn("selectorReview", inspect(modules.replace("mysql", "postgresql")))

        drifted = inspect(modules.replace("junit-jupiter:2.0.1", "junit-jupiter:2.0.10"))
        gap, = drifted["extensionsNeeded"]
        self.assertEqual((gap["source"], gap["line"]), ("testcontainers-helpers", 2))
        self.assertEqual([s["line"] for s in drifted["checkedSources"]], [1])
        self.assertIn("selectorReview", drifted)

        controls = ('testImplementation(platform("org.testcontainers:testcontainers-bom:2.0.1"))\n'
                    'testImplementation("org.testcontainers:testcontainers-bom:2.0.1")\n'
                    'testImplementation("org.testcontainers:testcontainers-platform:2.0.1")\n'
                    'testImplementation("org.example:testcontainers-mysql:2.0.1")\n'
                    'testImplementation("org.testcontainers:other:2.0.1")\n')
        result = inspect(controls)
        self.assertNotIn("checkedSources", result)
        self.assertNotIn("testcontainers-helpers", [g["source"] for g in result.get("extensionsNeeded", [])])

    def test_compose_forwarder_requires_testcontainers_type(self):
        package = "org.testcontainers.containers."
        socat = "alpine/socat:1.7.4.3-r0@sha256:" + "a" * 64
        for path, prefix, expected in (
                ("Test.java", f"new {package}ComposeContainer", True),
                ("Test.kt", f"val stack = {package}ComposeContainer", True),
                ("Test.java", f"import {package}*;\nnew ComposeContainer", True),
                ("Test.kt", f"import {package}ComposeContainer\nComposeContainer", True),
                ("Test.kt", f"import {package}ComposeContainer as Stack\nStack", True),
                ("Test.java", "import example.ComposeContainer;\nnew ComposeContainer", False),
                ("Test.java", f"import {package}*;\nimport example.ComposeContainer;\nnew ComposeContainer", False),
                ("Test.kt", f"import {package}*\nOtherContainer", False),
                ("Test.kt", f"/* {package}ComposeContainer(file) */\nOtherContainer", False)):
            with self.subTest(prefix=prefix):
                Path(path).write_text(prefix + '(file).withExposedService("db", 5432)\n'
                                      '    .withExposedService\n    ("api", 8080)\n')
                for images in ([], [socat]):
                    report = {}
                    policy = dict(delivery=dict(testcontainers=dict(version="2.0.1", images=images)))
                    sources.inspect(self.root, [path], policy, report)
                    gaps = [g["line"] for g in report.get("extensionsNeeded", []) if g["source"] == "compose-forwarder"]
                    checked = [s["line"] for s in report.get("checkedSources", [])
                               if s["source"] == "Compose forwarder in helper list"]
                    line = prefix.count("\n") + 1
                    self.assertEqual(gaps, [line] if expected and not images else [])
                    self.assertEqual(checked, [line, line + 1] if expected and images else [])

    def test_helper_and_builder_inventory_exempts_only_generated_defaults(self):
        build = "build.gradle.kts"
        text = ('id("io.micronaut.docker") version "5.0.0"\n'
                'testImplementation("org.testcontainers:testcontainers:2.0.0")\n'
                'tasks.dockerfileNative {\n'
                '  doFirst { println("}") } // }\n'
                '  /* } */\n  /* multi-line\n     } */\n'
                '  graalImage.set("ghcr.io/graalvm/native-image-community@sha256:' + "a" * 64 + '")\n}\n')
        Path(build).write_text(text)
        Path("Test.kt").write_text("import org.testcontainers.containers.ComposeContainer\n"
                                  'container.withExposedService("db", 5432)\n')
        policy = dict(gradle=dict(files=[build]))

        def inspect():
            report = {}
            sources.inspect(self.root, [build, "Test.kt"], policy, report)
            return report

        gaps = inspect()["extensionsNeeded"]
        self.assertEqual({i["source"] for i in gaps}, {"testcontainers-helpers", "native-images", "compose-forwarder"})
        refs = [s + "@sha256:" + "b" * 64 for s in
                ["testcontainers/ryuk:0.14.0", "alpine:3.17", "alpine/socat:1.7.4.3-r0"]]
        policy["delivery"] = dict(testcontainers=dict(version="2.0.0", images=refs),
                                  images=[dict(name=pins.GRAAL, path=build, tag="25i6-25.0.5.1-ol9")])
        selectors = inspect()["selectorReview"][0]
        policy["delivery"]["testcontainers"]["selectors"] = selectors["fingerprint"]
        source = Path("Test.kt")
        original = source.read_text()
        for addition, changed in (('println(tableContainer)', False), ('if (enabled) GenericContainer("helper:1")', True),
                                  ('compose.withLocalCompose(true)', True)):
            source.write_text(original + addition + "\n")
            self.assertEqual(bool(inspect().get("selectorReview")), changed)
        source.write_text('GenericContainer(\n"helper:1"\n)\n')
        before = inspect()["selectorReview"][0]["fingerprint"]
        source.write_text('GenericContainer(\n"helper:2"\n)\n')
        self.assertNotEqual(inspect()["selectorReview"][0]["fingerprint"], before)
        config = policy["delivery"]["testcontainers"]
        for call in ('GenericContainer("helper:1")', 'new GenericContainer<>(\n"helper:2"\n)'):
            source.write_text(call + "\n")
            config["selectors"] = inspect()["selectorReview"][0]["fingerprint"]
            accepted = inspect()
            self.assertNotIn("selectorReview", accepted)
            self.assertEqual([g["source"] for g in accepted["extensionsNeeded"]], ["unmanaged image"])
        source.write_text('// GenericContainer("ignored:1")\n/*\nGenericContainer("ignored:2")\n*/\n'
                          'GenericContainer("helper:1.2.3@sha256:' + "c" * 64 + '")')
        policy["delivery"]["images"].append(dict(name="helper", path="Test.kt"))
        self.assertNotIn("extensionsNeeded", inspect())
        source.write_text(source.read_text() + '\nGenericContainer("helper:1.2.3-slim@sha256:' + "d" * 64 + '")')
        self.assertEqual(inspect()["extensionsNeeded"], [dict(path="Test.kt", line=6, source="unmanaged image")])
        policy["delivery"]["images"].pop()
        config["selectors"] = selectors["fingerprint"]
        source.write_text(original)
        items = list(pins.scan(self.root, policy["delivery"]))
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0]["pinned"], "sha256:" + "a" * 64)
        self.assertEqual(len(inspect()["checkedSources"]), 2)
        self.assertNotIn("manualSources", inspect())
        self.assertNotIn("extensionsNeeded", inspect())
        self.assertNotIn("selectorReview", inspect())
        for before, after, expected in (
                ("2.0.0", "2.1.0", {"testcontainers-helpers"}),
                ("5.0.0", "5.1.0", set()),
                ("  graalImage", '  from("example:2")\n  graalImage', {"native-images"})):
            with self.subTest(change=before):
                Path(build).write_text(text.replace(before, after))
                self.assertEqual({i["source"] for i in inspect().get("extensionsNeeded", [])}, expected)
        Path(build).write_text(text)
        refs.pop()
        self.assertEqual(inspect()["extensionsNeeded"][0]["source"], "compose-forwarder")
        refs.append("testcontainers/sshd:1.3.0@sha256:" + "b" * 64)
        sshd = list(pins.scan(self.root, policy["delivery"]))[-1]
        with patch.object(pins, "registry_json", side_effect=[
                dict(token="test"), dict(name="testcontainers/sshd", tags=["latest", "1.4.0", "1.5.0-rc1"])]), \
                patch.object(pins, "hub_tag", return_value=dict(identity=sshd["pinned"], published=registry.utc(1))):
            self.assertEqual(registry.decide(sshd, 10, policy)["status"], "ready")
        self.assertEqual((sshd["id"], sshd["latest"], sshd["agentEdit"]), ("image:testcontainers/sshd", "1.4.0", True))
        refs.append("private.example/org/another:1.2.3@sha256:" + "b" * 64)
        with self.assertRaises(ValueError):
            list(pins.scan(self.root, policy["delivery"]))

    def test_helper_update_from_eligibility_to_reviewed_runtime_selectors(self):
        old = "sha256:" + "a" * 64
        new = "sha256:" + "b" * 64
        helpers = dict(version="2.0.5", images=["alpine:3.17@" + old, "alpine/socat:1.7.4.3-r0@" + old])
        policy = dict(base="main", gate=self.policy["gate"], delivery=dict(testcontainers=helpers))
        update.save(Path(update.POLICY), policy)
        helpers["selectors"] = self.inventory()["selectorReview"][0]["fingerprint"]
        latest = {"library/alpine": "3.25.1", "alpine/socat": "1.8.1.3"}

        def check(mode, expected):
            report = {}
            with patch.object(pins, "hub_latest", side_effect=lambda repo, *_: latest[repo]), \
                    patch.object(pins, "hub_tag", side_effect=lambda repo, tag: dict(
                        identity=new if tag == latest[repo] else old, published=registry.utc(1))):
                self.assertEqual(update.workflow(mode, policy, self.folder.parent, self.folder, report), expected)
            return report

        eligible = check("scan", "scanned")
        self.assertCountEqual(eligible["agentUpdates"], ["image:alpine", "image:alpine/socat"])
        self.assertEqual(eligible["helperOverrides"], {"tinyimage.container.image": "alpine:3.25.1",
                                                      "socat.container.image": "alpine/socat:1.8.1.3"})
        helpers["images"] = [ref + "@" + new for ref in eligible["helperOverrides"].values()]
        update.save(Path(update.POLICY), policy)
        files = [Path("src", suite, "resources", "testcontainers.properties") for suite in ("test", "e2eTest")]
        defaults = {"tinyimage.container.image": "alpine:3.17", "socat.container.image": "alpine/socat:1.7.4.3-r0"}

        def resolve(path):
            # Model two independent classpaths falling back to the library's defaults.
            overrides = dict(line.split("=", 1) for line in path.read_text().splitlines()) if path.exists() else {}
            return defaults | overrides

        files[0].parent.mkdir(parents=True)
        files[0].write_text("".join(f"{key}={ref}@{new}\n" for key, ref in eligible["helperOverrides"].items()))
        invalid = self.inventory()
        self.assertNotIn("followUps", invalid)
        self.assertEqual([r["line"] for r in invalid["selectorReview"] if "line" in r], [1, 2])
        files[0].write_text(files[0].read_text().replace("@" + new, ""))
        test_only, = self.inventory()["selectorReview"]
        self.assertEqual(resolve(files[0]), eligible["helperOverrides"])
        self.assertEqual(resolve(files[1]), defaults)
        files[1].parent.mkdir(parents=True)
        files[1].write_text(files[0].read_text())
        for path in files:
            self.assertEqual(resolve(path), eligible["helperOverrides"])
        review = self.inventory()
        self.assertNotIn("followUps", review)
        fingerprint, = review["selectorReview"]
        self.assertNotEqual(fingerprint["fingerprint"], test_only["fingerprint"])
        self.assertCountEqual(fingerprint["inputs"], list(map(str, files)))
        self.assertEqual(len(review["checkedSources"]), 4)
        update.git("add", ".")
        update.git("commit", "-qm", "updated selectors awaiting review")
        for mode in ("verify", "run"):
            self.assertEqual(check(mode, "agent-updates-required")["selectorReview"], [fingerprint])
        helpers["selectors"] = fingerprint["fingerprint"]
        update.save(Path(update.POLICY), policy)
        result = check("scan", "scanned")
        self.assertEqual(result["counts"], {"current": 2})
        for field in ("selectorReview", "extensionsNeeded", "agentUpdates"):
            self.assertNotIn(field, result)
        files[0].write_text("tinyimage.container.image=alpine:3.17\n")
        self.assertTrue(any("line" in entry for entry in self.inventory()["selectorReview"]))
        files[0].write_text("tinyimage.container.image=alpine:3.25.1\n" * 2)
        self.assertTrue(any("duplicate" in entry["source"] for entry in self.inventory()["selectorReview"]))
        files[0].write_text("tinyimage.container.image=other:3.17\n")
        self.assertEqual(self.inventory()["followUps"], ["complete-coverage"])
        files[0].write_text("image.substitutor=example.Custom\n")
        self.assertEqual(self.inventory()["followUps"], ["complete-coverage"])

    def test_helper_age_drift_and_agent_updates(self):
        digest = "sha256:" + "a" * 64
        tag = dict(identity=digest, published=registry.utc(1))
        delivery = dict(testcontainers=dict(version="2.0.0", images=["alpine/socat:1.7.4.3-r0@" + digest]))
        policy = dict(base="main", gate=dict(type="inventory-only"), delivery=delivery)
        with patch.object(pins, "registry_json", side_effect=[
                dict(token="test"), dict(name="alpine/socat", tags=["1.7.4.3-r9", "1.7.4.3-r10", "latest"])]):
            self.assertEqual(pins.hub_latest("alpine/socat", "alpine/socat", ""), "1.7.4.3-r10")
        with patch.object(pins, "hub_latest", return_value="1.8.1.3"), \
                patch.object(pins, "hub_tag", side_effect=[tag, tag]), patch.object(gh_client, "authenticate"):
            self.assertEqual(update.workflow("scan", policy, self.folder.parent, self.folder, self.report), "scanned")
        self.assertEqual(self.report["agentUpdates"], ["image:alpine/socat"])
        self.assertEqual(self.report["counts"], {"ready": 1})
        items = json.loads((self.folder / "plan.json").read_text())
        with self.assertRaises(ValueError):
            pins.apply(self.root, items, delivery, 10)
        for mode, batch in (("run", items), ("verify", items), ("run", items + self.items)):
            with patch.object(update, "plan", return_value=batch):
                self.assertEqual(update.workflow(mode, self.policy, self.folder.parent, self.folder, {}),
                                 "agent-updates-required")
        for date, status in ((1, "ready"), (11, "cooling")):
            item, = pins.scan(self.root, delivery)
            replacement = dict(identity="sha256:" + "d" * 64, published=registry.utc(date))
            with patch.object(pins, "hub_latest", return_value=item["current"]), \
                    patch.object(pins, "hub_tag", return_value=replacement):
                self.assertEqual(registry.decide(item, 10, policy)["status"], status)
        for latest, installed, status in ((dict(tag, published=registry.utc(11)), tag, "cooling"),
                                           (tag, dict(tag, identity="sha256:" + "c" * 64), "audit")):
            item, = pins.scan(self.root, delivery)
            with patch.object(pins, "hub_latest", return_value="1.8.1.3"), \
                    patch.object(pins, "hub_tag", side_effect=[latest, installed]):
                self.assertEqual(registry.decide(item, 10, policy)["status"], status)

    def test_graal_checks_exact_manifest_release_line_and_package_date(self):
        digest = "sha256:" + "a" * 64
        ref = dict(name=pins.GRAAL, kind="image", id="image:" + pins.GRAAL, current="25.0.4",
                   pinned="sha256:" + "b" * 64, tag="25i2-25.0.4-ol9", agentEdit=True)
        tag = "25i6-25.0.5.1-ol9"
        tags = dict(name="graalvm/native-image-community", tags=[ref["tag"], tag, "25.0.8-muslib-ol9",
                    "25.0.6-ol10", "26.0.0-ol9", "25.0.8-ea-ol9", tag + "-20261124"])
        for date, status in ((None, "unknown"), (1, "ready"), (11, "cooling")):
            response = [dict(name=digest, created_at=registry.utc(date or 1),
                             metadata=dict(container=dict(tags=[tag])))] if date else []
            with patch.object(pins, "registry_json", side_effect=[dict(token="test"), tags, digest]), \
                    patch.object(gh_client, "call", return_value=json.dumps(response)):
                item = registry.decide(ref.copy(), 10, {})
            self.assertEqual(item["status"], status)
            self.assertEqual(item["imageTag"], tag)

    def test_playwright_install_uses_package_cooldown_only(self):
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
            self.assertIn("Missing Playwright package pin", [g["source"] for g in result["extensionsNeeded"]])

        result = inspect(build)
        self.assertNotIn("extensionsNeeded", result)
        self.assertEqual(result["acceptedSources"][0]["line"], 3)
        check_gap(build.replace(":1.65.0", ""))
        self.assertNotIn("extensionsNeeded", inspect(build.replace("chromium", "firefox")))
        mixed = inspect(build + 'mainClass.set("com.microsoft.playwright.CLI")\nargs("install")\n')
        self.assertNotIn("extensionsNeeded", mixed)

    def test_task_inputs_and_explicit_playwright_and_compose_exceptions(self):
        build = "build.gradle.kts"
        compose = "test/compose.yml"
        Path(build).write_text('''kotlin("jvm") version "2.0.0"
inputs
    .files(fileTree("ui/src"))
implementation(files("local.jar"))
testImplementation("com.microsoft.playwright:playwright:1.65.0")
val playwrightConfig by configurations.creating {
    extendsFrom(configurations.testImplementation.get())
}
classpath = playwrightConfig
mainClass.set("com.microsoft.playwright.CLI")
args("install", "--with-deps", "chromium")
''')
        Path(compose).parent.mkdir()
        Path(compose).write_text("  image: ${APP_IMAGE}\n  image: ${DB_IMAGE}\n  image: ${APP_IMAGE:-other}\n"
                                 "  build: https://example.org/build.git\n")
        policy = dict(gradle=dict(files=[build]))
        def inspect():
            report = {}
            sources.inspect(Path.cwd(), [build, compose], policy, report)
            return report
        self.assertEqual(len(inspect()["acceptedSources"]), 1)
        policy["delivery"] = dict(composeBuildOutputs={compose: "APP_IMAGE"})
        result = inspect()
        self.assertEqual([(i["path"], i["line"]) for i in result["acceptedSources"]], [(build, 10), (compose, 1)])
        self.assertEqual({(i["path"], i["line"]) for i in result["extensionsNeeded"]},
                         {(build, 4), (compose, 2), (compose, 3), (compose, 4)})
        self.assertNotIn("manualSources", inspect())
        self.assertNotIn("OS packages", json.dumps(inspect()))
        Path(build).write_text(Path(build).read_text() + 'exec("apt-get install other")\n')
        self.assertIn("external install or download", {i["source"] for i in inspect()["extensionsNeeded"]})
        Path(build).write_text(Path(build).read_text().replace("1.65.0", "1.66.0"))
        self.assertNotIn("playwright-browsers", json.dumps(inspect()))
        Path(build).write_text(Path(build).read_text().replace("chromium", "firefox"))
        self.assertEqual(len(inspect()["acceptedSources"]), 2)

    def test_locked_installs_distro_packages_and_loopback_probes(self):
        Path("dev.sh").write_text(
            'clean=(env -i "PATH=$PATH" "HOME=$HOME")\n'
            '"${clean[@]}" bun install --frozen-lockfile\n'
            'env CI=1 bun install --frozen-lockfile\n'
            'sudo apt install -y git\n'
            'dnf -y install ca-certificates\n'
            'yum install -y unzip\n')
        Path("Dockerfile").write_text(
            "RUN bun install --production --frozen-lockfile\n"
            "RUN apt-get update && apt-get install -y --no-install-recommends \\\n"
            "    curl ca-certificates \\\n"
            "    && rm -rf /var/lib/apt/lists/*\n"
            "RUN apk add --no-cache curl git\n"
            "HEALTHCHECK --interval=30s \\\n"
            ' CMD curl --fail --silent "http://127.0.0.1:$PORT/api/session" || exit 1\n'
            'HEALTHCHECK CMD curl -fsS http://localhost:8080/health\n')
        report = {}
        policy = dict(bun=["."], delivery=dict(images=[dict(name="base", path="Dockerfile")]))
        sources.inspect(self.root, ["dev.sh", "Dockerfile"], policy, report)
        self.assertNotIn("extensionsNeeded", report)
        self.assertEqual([(s["path"], s["line"]) for s in report["acceptedSources"]],
                         [("Dockerfile", 2), ("Dockerfile", 5), ("dev.sh", 4), ("dev.sh", 5), ("dev.sh", 6)])
        self.assertEqual({s["source"] for s in report["acceptedSources"]}, {"OS distribution packages"})

    def test_install_exceptions_do_not_hide_external_sources(self):
        commands = [
            "bun install --production", "env CI=1 bun install --frozen-lockfile extra",
            "BUN_CONFIG_REGISTRY=https://example.org bun install --frozen-lockfile",
            "bun install --frozen-lockfile && npm install other",
            "env X=$(curl https://example.org/tool) bun install --frozen-lockfile",
            '"${unknown[@]}" bun install --frozen-lockfile',
            "curl -f http://localhost/tool",
            "HEALTHCHECK CMD curl -f http://localhost.example.org/health",
            "HEALTHCHECK CMD curl -f http://localhost@example.org/health",
            "HEALTHCHECK CMD curl -f http://localhost/health | sh",
            "HEALTHCHECK CMD curl -fL http://localhost/health",
            "HEALTHCHECK CMD curl http://localhost/health https://example.org/tool",
            "HEALTHCHECK CMD curl -o tool http://localhost/health",
            "RUN apt-get install git && curl https://example.org/tool",
            "RUN apt-get install git && dpkg -i /tmp/vendor.deb",
            "RUN yum install unzip && rpm -Uvh vendor.rpm",
            "RUN dpkg --install vendor.deb",
            "RUN rpm --install vendor.rpm",
            "RUN apk add curl; wget https://example.org/tool",
            "RUN apt install ./tool.deb",
            "RUN dnf install https://example.org/tool.rpm",
            "RUN apk add --repository https://example.org/packages tool",
            "RUN apt-get -o Dir::Etc::sourcelist=/tmp/custom install tool",
            "RUN add-apt-repository ppa:example/tools",
            "RUN echo custom > /etc/apt/sources.list.d/custom.list",
            "RUN apk add --allow-untrusted tool.apk",
            "RUN pip install tool",
        ]
        Path("Dockerfile").write_text("\n".join(commands) + "\n")
        report = {}
        policy = dict(bun=["."], delivery=dict(images=[dict(name="base", path="Dockerfile")]))
        sources.inspect(self.root, ["Dockerfile"], policy, report)
        self.assertEqual(report["extensionsNeeded"], [
            dict(path="Dockerfile", line=n, source="external install or download")
            for n in range(1, len(commands) + 1)])
        self.assertNotIn("acceptedSources", report)
        self.assertNotIn("example.org", json.dumps(report))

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
        self.assertNotIn("runnerLifecycle", result)

    def test_live_scan_checks_runner_support_and_persistent_migration_consumers(self):
        workflow = ".github/workflows/ci.yml"
        Path(workflow).parent.mkdir(parents=True)
        Path(workflow).write_text("runs-on: ubuntu-26.04\n")
        compose = "docker-compose-e2e.yml"
        Path(compose).write_text("image: postgres:17.12@sha256:" + "b" * 64 +
                                 "\n#  - data:/var/lib/postgresql/data\n")
        Path("deploy.md").write_text("Copy docker-compose-e2e.yml and enable the named volume.")
        policy = dict(base="main", gate=dict(type="inventory-only"),
                      delivery=dict(workflows=[workflow], images=[dict(name="postgres", path=compose)]))
        catalog = b"\n## Available Images\n| Ubuntu | x64 | `ubuntu-26.04` | tools |\n"
        latest = dict(latest="19.0", identity="sha256:" + "c" * 64, published=registry.utc(1))
        with patch.object(gh_client, "authenticate"), patch.object(gh_client, "call", side_effect=[
                catalog, b"[[]]"]), patch.object(pins, "discover", return_value=latest):
            self.assertEqual("scanned", update.workflow("scan", policy, self.folder.parent, self.folder, self.report))
        self.assertEqual(self.report["runnerLifecycle"], [dict(label="ubuntu-26.04", status="listed",
                                                               announcements=[])])
        self.assertEqual({"audit": 1}, self.report["counts"])
        review, = self.report["majorReviews"]
        self.assertIn("deploy.md", review["references"])
        self.assertIn(compose, review["selectors"])
        self.assertIn("/var/lib/postgresql/data", review["storage"])

    def test_runner_retirement_and_unavailable_evidence(self):
        catalog = (b"\n## Available Images\n| Ubuntu | x64 | `ubuntu-22.04` | tools |\n"
                   b"| Ubuntu | x64 | `ubuntu-26.04` | tools |\n### Elsewhere\n"
                   b"| Past | x64 | `ubuntu-20.04` | tools |\n")
        notices = [[dict(number=1, title="Unrelated")],
                   [dict(number=2, title="[Ubuntu] The Ubuntu 22 based runner images will begin deprecation")]]
        labels = [dict(label="ubuntu-" + v + ".04") for v in ("22", "20", "22", "26")]
        with patch.object(gh_client, "call", side_effect=[catalog, json.dumps(notices)]):
            rows = github.runner_lifecycle(labels)
        self.assertEqual(["unlisted", "review", "listed"], [r["status"] for r in rows])
        self.assertEqual([2], rows[1]["announcements"])
        for failure in (gh_client.GitHubRequestFailed("private"), b"bad table"):
            with patch.object(gh_client, "call", side_effect=[failure]):
                self.assertEqual(github.runner_lifecycle(labels[:1]), [dict(label="ubuntu-22.04", status="unknown")])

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
        update.save(Path(update.POLICY), self.policy)
        with patch.object(pins, "discover", side_effect=ValueError("secret")), redirect_stdout(io.StringIO()):
            update.perform("scan", self.folder.parent, self.folder, self.report)
        self.assertEqual(self.report["unknownSources"], ["image:base"])
        self.assertIn("notice", self.report)
        self.assertNotIn("followUps", self.report)
        self.assertNotIn("secret", json.dumps(self.report))

    def test_bad_configured_source_blocks_with_location_and_without_leaking_spec(self):
        Path("package.json").write_text(json.dumps(dict(dependencies={"pkg": "git+https://secret@example.org"})))
        Path("bun.lock").write_text(json.dumps(dict(lockfileVersion=1, workspaces={"": {}}, packages={})))
        update.save(Path(update.POLICY), dict(self.policy, bun=["."]))
        result = self.inventory("scan")
        self.assertEqual(result["status"], "blocked")
        self.assertIn("package.json", {g["path"] for g in result["extensionsNeeded"]})
        self.assertEqual("ValueError", result["error"])
        self.assertEqual(["complete-coverage", "investigate-local-and-shared-runner"], result["followUps"])
        self.assertEqual(result["followUps"], self.status()["followUps"])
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

    def test_publish_preserves_literal_markdown_and_checks_readback(self):
        body = "Run `./gradlew test`.\n\n$(echo example)"
        url = "https://github.com/sample/project/pull/9"
        title = "chore: update dependencies"
        view = dict(headRefName="deps", headRefOid="head", baseRefName="main", baseRefOid=self.base,
                    isCrossRepository=False, isDraft=False, state="OPEN", title=title, body=body)

        def remote(args, **kwargs):
            if args[2] == "view":
                return json.dumps(view)
            self.assertEqual(args[-2:], ["--body-file", "-"])
            self.assertEqual(kwargs["input"], body)
            self.assertNotIn(body, args)
            return url

        pr = github.PullRequest("sample/project", "deps", "main", self.base, dict(required=["build"]), remote)
        scanner = Path("scanner.py").resolve()
        scanner.write_text("""import sys
from pathlib import Path
if sys.argv[1] == "--text":
    raw = sys.stdin.buffer.read()
    Path("checked-" + str(len(list(Path().glob("checked-*"))))).write_bytes(raw)
    if b"blocked" in raw:
        sys.exit(1)
else:
    assert sys.argv[1:] == ["--outgoing", %r, "--tip", "head"]
""" % self.base)
        with patch.dict(os.environ, DEPENDENCY_PRIVACY_SCANNER=str(scanner)), \
                patch.object(gh_client, "transport") as push:
            with self.assertRaisesRegex(ValueError, "privacy review required"):
                pr.publish("head", self.base, "blocked")
            push.assert_not_called()
            self.assertIsNone(pr.url)
            pr.publish("head", self.base, body)
            self.assertEqual(pr.url, url)
            self.assertEqual([Path(f"checked-{i}").read_bytes() for i in range(3, 6)],
                             [b"deps", title.encode(), body.encode()])
            view["body"] = "changed"
            with self.assertRaisesRegex(ValueError, "published PR text changed"):
                pr.publish("head", "head", body)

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
