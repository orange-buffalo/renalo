"""Offline black-box checks with synthetic credentials and disposable Git objects."""
import gzip
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile


SCRIPT = Path(__file__).resolve().with_name("scan.py")
MARKER = "fixture-private-identifier"
SAMPLE = "ghp_" + "A1b2" * 9


class Privacy(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        self.repo = root / "fixture"
        self.repo.mkdir()
        self.terms = root / "private.json"
        self.terms.write_text(json.dumps([MARKER, "hidden.example.org", "a+b.[c]"]))
        self.script = SCRIPT
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "test@example.org")

    def git(self, *args, data=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.check_output(["git", "-c", "core.hooksPath=" + os.devnull, *args],
                                       cwd=self.repo, env=env, input=data).decode().strip()

    def scan(self, code, *args, data=None, private=True):
        cmd = [sys.executable, "-IB", self.script, *args]
        if private:
            cmd.extend(["--private", self.terms])
        result = subprocess.run(cmd, cwd=self.repo, input=data, capture_output=True,
                                env=dict(os.environ, GIT_DIR="irrelevant", GIT_INDEX_FILE="other"))
        output = (result.stdout + result.stderr).decode()
        self.assertEqual(code, result.returncode, output)
        for literal in (MARKER, SAMPLE, "hidden.example.org", str(self.repo), "Traceback"):
            self.assertNotIn(literal, output)
        return output

    def test_staged_blob_not_worktree_even_before_first_commit(self):
        path = self.repo / "data"
        path.write_text(SAMPLE)
        self.git("add", ".")
        path.write_text("clean")
        self.assertIn("provider-token", self.scan(1, "--staged"))
        self.git("add", ".")
        path.write_text(SAMPLE)
        self.scan(0, "--staged")

    def test_path_with_control_character_and_symlink_blob(self):
        oid = self.git("hash-object", "-w", "--stdin", data=MARKER.encode())
        self.git("update-index", "--add", "--cacheinfo", "120000", oid, MARKER + "\npath")
        result = self.scan(1, "--staged")
        self.assertIn(":path-", result)
        self.assertIn(oid[:12], result)
        self.assertNotIn("\npath", result)

    def test_prior_leak_deleted_at_tip_and_empty_commit(self):
        self.git("commit", "--allow-empty", "-qm", "empty")
        base = self.git("rev-parse", "HEAD")
        (self.repo / "data").write_text(SAMPLE)
        self.git("add", ".")
        self.git("commit", "-qm", "add")
        self.git("rm", "-q", "data")
        self.git("commit", "-qm", "remove")
        self.git("commit", "--allow-empty", "-qm", MARKER)
        tip = self.git("rev-parse", "HEAD")
        self.scan(0, "--tree")
        self.scan(0, "--staged")
        result = self.scan(1, "--outgoing", base, "--tip", tip)
        for finding in ("provider-token", "private-term", "commits 3"):
            self.assertIn(finding, result)
        self.git("tag", "-a", "release", "-m", "hidden.example.org")
        self.assertIn("private-term tag:", self.scan(1, "--history"))
        self.scan(2, "--outgoing", "--all")
        self.scan(2, "--outgoing", "0" * len(base))

    def test_ref_author_and_merged_branch(self):
        self.git("commit", "--allow-empty", "-qm", "empty")
        main = self.git("branch", "--show-current")
        self.git("checkout", "-qb", MARKER)
        self.assertIn("private-term branch", self.scan(1, "--staged"))
        (self.repo / ".hidden").write_text("data")
        self.git("add", ".")
        self.git("commit", "-qm", "side", "--author", "Fixture <test@hidden.example.org>")
        self.git("checkout", "-q", main)
        self.git("merge", "--no-ff", "-qm", "merge", MARKER)
        result = self.scan(1, "--history")
        for finding in ("private-term ref-", "private-term commit-", "commits 3"):
            self.assertIn(finding, result)

    def test_nested_tag_only_reachable_via_outer_tag(self):
        self.git("commit", "--allow-empty", "-qm", "release")
        self.git("tag", "-a", "inner", "-m", MARKER)
        self.git("-c", "advice.nestedTag=false", "tag", "-a", "outer", "-m", "release", "inner")
        self.git("tag", "-d", "inner")
        self.assertIn("private-term tag:", self.scan(1, "--history"))

    def test_text_and_private_literals(self):
        for sample in (MARKER.upper(), "%68idden.example.org", "hidden\\u002eexample.org", "a+b.[c]"):
            self.assertIn("private-term", self.scan(1, "--text", data=sample.encode()))
        self.scan(0, "--text", data=b"aaabxc")
        self.scan(0, "--text", data=MARKER.encode(), private=False)
        for sample in (b"", b"{}", b"[]", b'[""]', b"[false]", b'["bad", " "]'):
            self.terms.write_bytes(sample)
            self.scan(2, "--text", data=b"fine")
        self.terms.unlink()
        self.scan(2, "--text", data=b"fine")
        self.scan(2, "--text", data=b"", private=False)

    def test_credentials_and_controls(self):
        for sample in (SAMPLE, "ghs_" + "a" * 36, "github_pat_" + "a" * 82, "glpat-" + "a" * 20,
                       "npm_" + "a" * 36, "pypi-" + "AgEIcHlwaS5vcmc" + "a" * 56,
                       "sk_live_" + "a" * 24, "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
                       "Authorization: " + "Bearer " + "a" * 24):
            self.scan(1, "--text", data=sample.encode(), private=False)
        self.scan(0, "--text", data=b"public@example.com\n${API_KEY}\n" + SAMPLE[:-1].encode())
        self.scan(1, "--text", data=MARKER.encode("utf-16"))
        self.scan(3, "--text", data=b"image\0data")
        for sample in ("/home/" + "fixture/cache", "C:\\\\Users\\\\Fixture", "http://10." + "1.2.3",
                       "db." + "internal", "person@" + "private.test", "api_key=" + "sample1234",
                       "https://user:" + "pass@service.example.org"):
            self.scan(3, "--text", data=sample.encode())

    def test_artifact_checks_nested_data_and_never_extracts(self):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w:gz") as tar:
            member = tarfile.TarInfo("../outside")
            member.size = len(SAMPLE)
            tar.addfile(member, io.BytesIO(SAMPLE.encode()))
        with zipfile.ZipFile(self.repo / "release.zip", "w") as archive:
            archive.writestr(MARKER + ".tgz", stream.getvalue())
        result = self.scan(1, "--artifact", "release.zip")
        self.assertIn("provider-token", result)
        self.assertIn("private-term", result)
        self.assertFalse((self.repo.parent / "outside").exists())
        (self.repo / "bad.tgz").write_bytes(b"not an archive")
        self.scan(2, "--artifact", "bad.tgz")

    def test_extra_archive_bytes_and_malformed_zip(self):
        for name in ("empty.tar", "empty.zip"):
            path = self.repo / name
            if name.endswith(".tar"):
                tarfile.open(path, "w").close()
            else:
                zipfile.ZipFile(path, "w").close()
            with path.open("ab") as stream:
                stream.write(MARKER.encode())
            self.assertIn("private-term", self.scan(1, "--artifact", path))
        path.write_text("not a zip")
        self.scan(2, "--artifact", path)
        with zipfile.ZipFile(path, "w") as archive:
            info = zipfile.ZipInfo("file")
            info.extra = b"\xfe\xca" + len(SAMPLE).to_bytes(2, "little") + SAMPLE.encode()
            archive.writestr(info, b"safe")
        self.assertIn("provider-token", self.scan(1, "--artifact", path))
        compressed = self.repo / "compressed.tgz"
        compressed.write_bytes(gzip.compress((self.repo / "empty.tar").read_bytes()))
        self.assertIn("private-term", self.scan(1, "--artifact", compressed))

    def test_alternate_object_stores_stop_the_scan(self):
        (self.repo / ".git/objects/info/alternates").write_text("")
        self.scan(2, "--staged")

    def test_standalone_and_broken_install(self):
        self.script = self.repo / "scan.py"
        shutil.copyfile(SCRIPT, self.script)
        self.scan(2, "--text", data=b"clean")
        rules = self.repo / "rules.json"
        rules.write_bytes(SCRIPT.with_name("rules.json").read_bytes())
        self.scan(0, "--text", data=b"clean", private=False)
        rules.write_text('{"block":{"bad":"["},"review":{"valid":"literal"}}')
        self.scan(2, "--text", data=b"clean")


if __name__ == "__main__":
    unittest.main()
