"""Offline publication review. Output contains categories and opaque locations only."""
import argparse
import bz2
from collections import Counter
import gzip
from hashlib import sha256
import io
import json
import lzma
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from urllib.parse import unquote
import zipfile


LIMIT = 16 * 1024 * 1024
SENSITIVE = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\..*)?|\.netrc|\.npmrc|\.pypirc|\.git-credentials|"
    r"id_(?:rsa|ed25519|ecdsa)|credentials(?:\.json)?|[^/]+\.(?:key|pem|p12|pfx|jks|kdbx))$")
OID = re.compile(rb"(?:[a-f0-9]{40}|[a-f0-9]{64})")


def check(condition):
    if not condition:
        raise ValueError()


def git(*args, batch=False):
    # No hooks, external diffs, user config, replacement objects or lazy network fetch.
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0",
               GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_GRAFT_FILE=os.devnull, LC_ALL="C")
    cmd = ["git", "--no-pager", "--no-replace-objects", "-c", "core.fsmonitor=false",
           "-c", "core.hooksPath=" + os.devnull, "-c", "log.showSignature=false", *args]
    if batch:
        return subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
    return subprocess.check_output(cmd, env=env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def normalize(text):
    text = unquote(text)
    text = re.sub(r"\\(?:u00|x)([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), text)
    return text.replace("\\\\", "/").replace("\\", "/")


def rules(private):
    data = json.loads(Path(__file__).with_name("rules.json").read_text(encoding="utf8"))
    check(set(data) == {"review", "block"} and all(data.values()))
    result = []
    for level, group in data.items():
        for name, pattern in group.items():
            check(re.fullmatch("[a-z-]{2,40}", name) and pattern)
            result.append((level, name, re.compile(pattern)))
    if private is not None:
        check(private.is_absolute() and private.is_file() and not private.is_symlink()
              and private.stat().st_size <= 65536)
        terms = json.loads(private.read_text(encoding="utf8"))
        check(isinstance(terms, list) and terms and all(
            isinstance(t, str) and t.strip() == t and len(t) >= 3 and t.isprintable() for t in terms))
        result.append(("block", "private-term", re.compile(
            "|".join(re.escape(normalize(t)) for t in terms), re.I)))
    return result


class Scan:
    def __init__(self, private):
        self.rules = rules(private)
        self.counts = Counter()
        self.objects = {}
        self.paths = set()
        self.commits = 0
        self.remaining = 128 * 1024 * 1024
        self.members = 10000

    def report(self, level, rule, where, line=0):
        self.counts[level] += 1
        print(level, rule, where, line)

    def inspect(self, raw, where, container=False):
        if not container and raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16", "replace")
        else:
            text = raw.decode("utf8", "replace")
        if not container and ("\x00" in text or "\ufffd" in text or
                              text.startswith("version https://git-lfs.github.com/spec/")):
            self.report("review", "binary-or-external", where)
        variants = [text]
        if "%" in text or "\\" in text:
            variants.append(normalize(text))
        for level, name, pattern in self.rules:
            for variant in variants:
                match = pattern.search(variant)
                if match:
                    self.report(level, name, where, variant.count("\n", 0, match.start()) + 1)
                    break

    def path(self, raw, where):
        if raw in self.paths:
            return
        self.paths.add(raw)
        where += ":path-" + sha256(raw).hexdigest()[:16]
        self.inspect(raw, where)
        name = normalize(raw.decode("utf8", "replace"))
        if SENSITIVE.search(name):
            self.report("review", "sensitive-name", where)

    def queue(self, oid, kind, where):
        check(OID.fullmatch(oid))
        self.objects.setdefault(oid, (kind, where + ":" + oid[:12].decode()))

    def changes(self, data):
        # Git -z keeps even newlines and diff-like filenames unambiguous.
        fields = iter(data.split(b"\0"))
        where = "index"
        for field in fields:
            if not field:
                continue
            if OID.fullmatch(field):
                where = "commit-" + field[:12].decode()
                self.queue(field, "commit", where)
                continue
            old_mode, mode, old, oid, status = field.lstrip(b"\n").split()
            check(old_mode.startswith(b":") and status in (b"A", b"M", b"D", b"T"))
            path = next(fields)
            self.path(path, where)
            if status == b"D":
                continue
            if mode == b"160000":
                self.report("review", "submodule", where)
            else:
                self.queue(oid, "blob", where)

    def read_objects(self):
        with git("cat-file", "--batch", batch=True) as proc:
            try:
                pending = list(self.objects)
                for oid in pending:
                    kind, where = self.objects[oid]
                    proc.stdin.write(oid + b"\n")
                    proc.stdin.flush()
                    actual, obj_type, size = proc.stdout.readline().split()
                    check(actual == oid and obj_type.decode() == kind and 0 <= int(size) <= LIMIT)
                    raw = proc.stdout.read(int(size))
                    check(len(raw) == int(size) and proc.stdout.read(1) == b"\n")
                    self.commits += kind == "commit"
                    self.inspect(raw, where)
                    if kind == "tag":
                        target, target_type = raw.split(b"\n", 2)[:2]
                        check(target.startswith(b"object ") and OID.fullmatch(target[7:]))
                        if target_type == b"type tag" and target[7:] not in self.objects:
                            self.queue(target[7:], "tag", "tag")
                            pending.append(target[7:])
                        elif target_type not in (b"type commit", b"type tag"):
                            self.report("review", "non-commit-tag", where)
            except BaseException:
                proc.kill()
                raise
            proc.stdin.close()
            check(proc.wait() == 0)

    def repository(self, args):
        check(git("rev-parse", "--show-prefix") == b"\n")
        for source in ("objects/info/alternates", "objects/info/http-alternates"):
            path = git("rev-parse", "--git-path", source).rstrip(b"\n")
            check(not os.path.lexists(os.fsdecode(path)))
        try:
            self.inspect(git("symbolic-ref", "-q", "HEAD"), "branch")
        except subprocess.CalledProcessError as exc:
            check(exc.returncode == 1 and OID.fullmatch(git("rev-parse", "--verify", "HEAD").strip()))
        diff = ["--raw", "--no-abbrev", "--no-renames", "--no-ext-diff", "--no-textconv",
                "--ignore-submodules=none", "-z"]
        if args.staged:
            self.changes(git("diff", "--cached", *diff, "--"))
        elif args.tree:
            for record in git("ls-tree", "-r", "-z", "HEAD").split(b"\0"):
                if not record:
                    continue
                meta, path = record.split(b"\t", 1)
                mode, kind, oid = meta.split()
                self.path(path, "tree")
                if kind == b"blob":
                    self.queue(oid, "blob", "tree")
                else:
                    self.report("review", "submodule", "tree")
        else:
            check(git("rev-parse", "--is-shallow-repository").strip() == b"false")
            revisions = ["--all", "HEAD"]
            if args.outgoing:
                tip = args.tip or git("rev-parse", "HEAD").decode().strip()
                for ref in (args.outgoing, tip):
                    check(OID.fullmatch(ref.encode()) and git("cat-file", "-t", ref) == b"commit\n")
                revisions = [args.outgoing + ".." + tip]
            else:
                for ref in git("for-each-ref", "--format=%(objectname) %(objecttype) %(refname)").splitlines():
                    oid, kind, name = ref.split(b" ", 2)
                    self.inspect(name, "ref-" + oid[:12].decode())
                    if kind == b"tag":
                        self.queue(oid, "tag", "tag")
                    elif kind != b"commit":
                        self.report("review", "non-commit-ref", "ref")
            self.changes(git("log", "--format=%x00%H", "-m", "--root", "--no-show-signature",
                             *diff, *revisions, "--"))
        self.read_objects()

    def artifact(self, name, data, depth=0):
        self.members -= 1
        self.remaining -= len(data)
        check(self.members >= 0 and self.remaining >= 0 and depth <= 4)
        self.path(name, "artifact")
        where = "artifact-" + sha256(name).hexdigest()[:16]
        stream = io.BytesIO(data)
        if zipfile.is_zipfile(stream):
            self.inspect(data, where, container=True)
            with zipfile.ZipFile(stream) as archive:
                self.inspect(archive.comment, where)
                for entry in archive.infolist():
                    check(entry.file_size <= min(self.remaining, LIMIT))
                    self.inspect(entry.comment, where)
                    self.artifact(entry.orig_filename.encode(), archive.read(entry), depth + 1)
        elif name.lower().endswith((b".tar", b".tgz", b".tar.gz", b".tar.xz", b".tar.bz2")):
            self.inspect(data, where, container=True)
            stream.seek(0)
            for magic, reader in ((b"\x1f\x8b", gzip.open), (b"BZh", bz2.open), (b"\xfd7zXZ", lzma.open)):
                if data.startswith(magic):
                    with reader(stream, "rb") as compressed:
                        expanded = compressed.read(min(self.remaining, LIMIT) + 1)
                    check(len(expanded) <= min(self.remaining, LIMIT))
                    self.remaining -= len(expanded)
                    self.inspect(expanded, where, container=True)
                    stream = io.BytesIO(expanded)
                    break
            with tarfile.open(fileobj=stream, mode="r:") as archive:
                for entry in archive:
                    check(entry.size <= min(self.remaining, LIMIT))
                    check(entry.isfile() or entry.isdir() or entry.issym() or entry.islnk())
                    self.inspect(str((entry.uname, entry.gname, entry.pax_headers)).encode(), where)
                    raw = archive.extractfile(entry).read() if entry.isfile() else os.fsencode(entry.linkname)
                    self.artifact(os.fsencode(entry.name), raw, depth + 1)
        else:
            check(not name.lower().endswith((b".zip", b".jar", b".whl")))
            self.inspect(data, where)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. See --help.\n")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    for flag in ("staged", "tree", "history", "text"):
        mode.add_argument("--" + flag, action="store_true")
    mode.add_argument("--outgoing", metavar="BASE_SHA")
    mode.add_argument("--artifact", type=Path)
    parser.add_argument("--tip", metavar="TIP_SHA")
    parser.add_argument("--private", type=Path, help="Absolute path to a private JSON list of literals")
    args = parser.parse_args()
    try:
        check(args.outgoing != "" and (args.tip is None or (args.tip and args.outgoing)))
        scan = Scan(args.private)
        if args.text:
            data = sys.stdin.buffer.read(LIMIT + 1)
            check(0 < len(data) <= LIMIT)
            scan.inspect(data, "text")
        elif args.artifact:
            path = args.artifact
            check(path.is_file() and not path.is_symlink() and path.stat().st_size <= LIMIT)
            scan.artifact(os.fsencode(path.name), path.read_bytes())
        else:
            scan.repository(args)
        print("commits", scan.commits, "objects", len(scan.objects), "paths", len(scan.paths),
              "block", scan.counts["block"], "review", scan.counts["review"])
        return 1 if scan.counts["block"] else 3 if scan.counts["review"] else 0
    except Exception:
        print("Incomplete scan. Check scope, Git objects, rule files and size limits.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
