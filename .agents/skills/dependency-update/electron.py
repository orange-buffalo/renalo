"""Bind a direct Bun Electron pin to its official runtime archives."""
import base64
import gzip
import hashlib
import http.client
import io
import json
from pathlib import Path
import re
import tarfile
import tempfile
import zlib

import gh_client
import pins
import registry
from registry import require

REPO = "electron/electron"
TARGETS = {"linux-x64", "linux-arm64"}
SUMS = "SHASUMS256.txt"


def configure(items, policy, report):
    configured = policy.get("electron", {})
    require(isinstance(configured, dict), "expected Electron targets by Bun root")
    found = set()
    for item in items:
        if item["name"] != "electron":
            continue
        path = item["path"]
        require(path not in found, "duplicate Electron declaration")
        found.add(path)
        if path not in configured:
            report.setdefault("extensionsNeeded", []).append(dict(
                path=str(Path(path) / "package.json"), source="Configure Electron runtime targets"))
            continue
        targets = configured[path]
        require(isinstance(targets, list) and targets and all(t in TARGETS for t in targets)
                and len(set(targets)) == len(targets), "unsupported or duplicate Electron targets")
        item["electronTargets"] = targets
        report.setdefault("electronTargets", {})[item["id"]] = targets
    require(configured.keys() <= found, "missing direct Bun Electron dependency")


def package_checksums(version, integrity):
    """The locked npm tarball anchors the expected hashes even if a release is replaced."""
    raw = registry.request(f"https://registry.npmjs.org/electron/-/electron-{version}.tgz")
    actual = base64.b64encode(hashlib.sha512(raw).digest()).decode()
    require("sha512-" + actual == integrity, "Electron npm tarball integrity mismatch")
    # Read one data file, never extract the package or run its installer.
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as package:
        data = package.read(8 * 1024 * 1024)
    require(len(data) < 8 * 1024 * 1024, "oversized Electron npm package")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        entries = [e for e in archive if e.name == "package/checksums.json"]
        require(len(entries) == 1 and entries[0].isfile() and entries[0].size <= len(data),
                "missing or ambiguous Electron checksums")
        with archive.extractfile(entries[0]) as file:
            return json.load(file)


def verify_file(path, digest):
    require(not path.is_symlink() and path.is_file(), "invalid Electron asset")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    require("sha256:" + actual == digest, "Electron asset digest mismatch")


def archives(version, targets, integrity, cache):
    require(re.fullmatch(pins.SEMVER, version, re.ASCII), "invalid Electron version")
    tag = "v" + version
    release = json.loads(gh_client.api(f"repos/{REPO}/releases/tags/{tag}"))
    require(release["tag_name"] == tag and release["draft"] is False
            and release["prerelease"] is False and type(release["id"]) is int,
            "unconfirmed Electron release")
    names = [f"electron-{tag}-{target}.zip" for target in targets]
    assets = list(pins.pages(REPO, f"releases/{release['id']}/assets"))
    expected = {}
    for name in [SUMS, *names]:
        matches = [a for a in assets if a["name"] == name]
        require(len(matches) == 1 and matches[0]["state"] == "uploaded"
                and re.fullmatch(pins.DIGEST, matches[0]["digest"] or ""),
                "missing or ambiguous Electron asset")
        expected[name] = matches[0]["digest"]
    package = package_checksums(version, integrity)
    cache.mkdir(mode=0o700, exist_ok=True)
    require(not cache.is_symlink(), "invalid Electron cache")
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        folder = Path(tmp)
        gh_client.download(REPO, tag, SUMS, folder / SUMS)
        verify_file(folder / SUMS, expected[SUMS])
        checksums = {}
        for line in (folder / SUMS).read_text(encoding="ascii").splitlines():
            match = re.fullmatch(r"([a-f0-9]{64})[ \t]+\*?(\S+)", line)
            require(match and match[2] not in checksums, "invalid Electron checksum list")
            checksums[match[2]] = match[1]
        for name in names:
            digest = expected[name]
            require(checksums.get(name) == digest[7:] == package[name],
                    "Electron checksum sources disagree")
            cached = cache / digest[7:]
            if cached.exists() or cached.is_symlink():
                verify_file(cached, digest)
            else:
                gh_client.download(REPO, tag, name, folder / name)
                verify_file(folder / name, digest)
                (folder / name).replace(cached)
    return expected


def check(item, cache):
    if item["status"] == "unknown":
        return
    try:
        _, _, _, hashes = registry.npm("electron")
        require(hashes[item["current"]] == item["integrity"], "Electron lock integrity mismatch")
        item["electronArchives"] = {
            v: archives(v, item["electronTargets"], hashes[v], cache)
            for v in dict.fromkeys([item["current"], item["latest"]])
        }
        item["electronIntegrity"] = hashes[item["latest"]]
    except (OSError, EOFError, http.client.IncompleteRead, tarfile.TarError, zlib.error,
            ValueError, KeyError, TypeError, gh_client.GitHubRequestFailed):
        item.update(status="unknown", reason="missing or inconsistent Electron runtime evidence")


def verified(item, before, cutoff):
    """Reject a stale or pre-adapter plan before editing the manifest."""
    targets = item.get("electronTargets")
    if not targets or not item.get("electronIntegrity") or item.get("status") != "ready":
        return False
    if before != ("electron", item["current"], item.get("integrity")) or registry.timestamp(item["published"]) > cutoff:
        return False
    for version in (item["current"], item["latest"]):
        evidence = item.get("electronArchives", {}).get(version, {})
        for name in [SUMS, *(f"electron-v{version}-{target}.zip" for target in targets)]:
            if not re.fullmatch(pins.DIGEST, evidence.get(name, "")):
                return False
    return True
