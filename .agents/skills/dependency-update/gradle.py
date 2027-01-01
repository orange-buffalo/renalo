"""Kotlin DSL literal pins, Gradle's native strict SHA-256 inventory and age gate."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

import gh_client
from registry import artifact_date, parallel, require, timestamp

XML = "gradle/verification-metadata.xml"
WRAPPER = "gradle/wrapper/gradle-wrapper.properties"
JAR = "gradle/wrapper/gradle-wrapper.jar"
VERSION = r"(\d+(?:\.\d+){1,3})"
PLUGIN = (r'^[ \t]*(?:id|kotlin)\("([\w.-]+)"\)[ \t]+version[ \t]*'
          r'(?P<paren>\()?[ \t]*"' + VERSION + r'"(?(paren)[ \t]*\))'
          r'[ \t]*(?:apply[ \t]+false[ \t]*)?(?://.*)?$')
PLATFORM = "io.micronaut.platform:micronaut-platform"


def seed_distribution(root, home):
    """Preload via gh instead of letting Gradle follow a public GitHub redirect."""
    text = (root / WRAPPER).read_text().replace(r"\:", ":")
    match = re.search(r"^distributionUrl=(https://services\.gradle\.org/distributions/"
                      r"(gradle-" + VERSION + r"-bin)\.zip)$", text, re.M)
    digest = re.search(r"^distributionSha256Sum=([a-f0-9]{64})$", text, re.M)
    require(match and digest, "expected a pinned Gradle distribution")
    url, name, version = match.groups()
    for key, value in (("distributionBase", "GRADLE_USER_HOME"), ("zipStoreBase", "GRADLE_USER_HOME"),
                       ("distributionPath", "wrapper/dists"), ("zipStorePath", "wrapper/dists")):
        require(re.findall("^" + key + "=(.*)$", text, re.M) in ([], [value]), "custom wrapper path")
    # Gradle's URL cache key; only SHA-256 verifies the archive.
    number = int(hashlib.md5(url.encode(), usedforsecurity=False).hexdigest(), 16)
    key = ""
    while number:
        number, digit = divmod(number, 36)
        key = "0123456789abcdefghijklmnopqrstuvwxyz"[digit] + key
    folder = home / "wrapper/dists" / name / key
    archive = folder / (name + ".zip")
    if (folder / (name + ".zip.ok")).is_file() and (folder / f"gradle-{version}/bin/gradle").is_file():
        return
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        path = Path(tmp) / archive.name
        gh_client.download("gradle/gradle-distributions", "v" + version, archive.name, path)
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest[1], "bad Gradle distribution")
        path.replace(archive)


def declarations(root, path):
    text = (root / path).read_text()
    patterns = {
        "plugin": PLUGIN,
        "maven": r'^[ \t]*\w+\((?:platform\()?"([\w.-]+:[\w.-]+):' + VERSION + '"',
        "micronaut": r'^\s*(micronaut)\s*\{\s*version\("' + VERSION + r'"\)',
        "ktlint": r'^\s*(ktlint)\s*\{\s*version\.set\("' + VERSION + r'"\)',
    }
    for block in re.finditer(r"^[ \t]*ktlint\s*\{([^{}]*)", text, re.M):
        setters = re.findall(r"\bversion\s*(?:\.\s*set\b|=)", block[1])
        if setters:
            require(len(setters) == 1 and re.match(patterns["ktlint"], block[0]),
                    "unsupported ktlint version")
    for kind, pattern in patterns.items():
        for match in re.finditer(pattern, text, re.M):
            name, current = match[1], match[match.re.groups]
            if kind == "plugin":
                if match[0].lstrip().startswith("kotlin("):
                    name = "org.jetbrains.kotlin." + name
                name = f"{name}:{name}.gradle.plugin"
            elif kind == "micronaut":
                name = PLATFORM
            elif kind == "ktlint":
                name = "com.pinterest.ktlint:ktlint-cli"
            yield ("maven" if kind == "ktlint" else kind), name, current, path, match.start(match.re.groups)

    if re.search(r"^\s*micronaut\s*\{\s*version\.set\(", text, re.M):
        require(path == "build.gradle.kts" and re.search(
            r"^val micronautVersion: String by project$", text, re.M) and re.search(
            r"^\s*micronaut\s*\{\s*version\.set\(micronautVersion\)\s*$", text, re.M),
            "unsupported Micronaut project property")
        props = root / "gradle.properties"
        require(not props.is_symlink(), "linked Gradle properties")
        data = props.read_text()
        match = re.search(r"^micronautVersion=" + VERSION + "$", data, re.M)
        require(match and len(re.findall(r"^\s*micronautVersion\b", data, re.M)) == 1,
                "expected one literal micronautVersion")
        yield "micronaut", PLATFORM, match[1], "gradle.properties", match.start(1)

    # Never silently drop literal pins when a project adopts a new version syntax.
    for line in text.splitlines():
        if re.match(r'^\s*(?:(?:id|kotlin)\("[\w.-]+"\)\s+version\b|\w+\((?:platform\()?"[\w.-]+:[\w.-]+:)', line):
            require(any(re.match(pattern, line) for pattern in patterns.values()),
                    f"unsupported Gradle version in {path}")


def scan(root, config):
    for path in config["files"]:
        found = {}
        for kind, name, current, source, offset in declarations(root, path):
            key = f"{kind}:{name}"
            if key in found:
                item = found[key]
                require(kind == "maven" and item["current"] == current,
                        f"inconsistent or repeated Gradle pin: {key}")
                item.setdefault("otherOffsets", []).append(offset)
            else:
                found[key] = dict(kind=kind, name=name, current=current, path=source, id=key, offset=offset)
        yield from found.values()
    if config.get("wrapper"):
        text = (root / WRAPPER).read_text()
        match = re.search(r"^distributionUrl=https\\://services\.gradle\.org/distributions/gradle-"
                          + VERSION + r"-bin\.zip$", text, re.M)
        require(match and re.search(r"^distributionSha256Sum=[a-f0-9]{64}$", text, re.M),
                "expected pinned official Gradle distribution")
        yield dict(kind="wrapper", name="gradle", id="wrapper:gradle",
                   current=match[1], path=WRAPPER, offset=match.start(1))


def inventory(path):
    root = ET.parse(path)
    config = root.find("{*}configuration")
    require(config is not None and config.findtext("{*}verify-metadata") == "true"
            and len(config) == 2 and config.findtext("{*}verify-signatures") == "false",
            "expected SHA-256 verification including metadata, no trust exemptions")
    hashes = {}
    for component in root.findall("{*}components/{*}component"):
        gav = ":".join(component.attrib[k] for k in ("group", "name", "version"))
        for artifact in component:
            key = (gav, artifact.attrib["name"])
            sha = artifact.find("{*}sha256")
            require(len(artifact) == 1 and sha is not None and not len(sha)
                    and re.fullmatch("[a-f0-9]{64}", sha.attrib["value"]) and key not in hashes,
                    f"ambiguous Gradle hash {key}")
            hashes[key] = sha.attrib["value"]
    require(hashes, "empty Gradle inventory")
    return hashes


def evidence(key, cutoff):
    gav, filename = key
    coord, v = gav.rsplit(":", 1)
    require("snapshot" not in v.lower(), f"mutable snapshot: {gav}")
    row = artifact_date(coord, v, filename, portal=coord.endswith(".gradle.plugin"))
    require(timestamp(row["published"]) <= cutoff, f"cooling {row}")
    return row


def delta(old, new, cutoff):
    for key in old.keys() & new.keys():
        require(old[key] == new[key], f"Gradle hash changed: {key}")
    return parallel(lambda key: evidence(key, cutoff), sorted(new.keys() - old.keys()))


def edit_pins(root, items):
    files = set()
    edits = [(offset, item) for item in items for offset in [item["offset"], *item.get("otherOffsets", [])]]
    for offset, item in sorted(edits, key=lambda pair: -pair[0]):
        path, v = root / item["path"], item["latest"]
        text = path.read_text()
        require(text[offset:].startswith(item["current"]), "stale Gradle selection")
        text = text[:offset] + v + text[offset + len(item["current"]):]
        if item["kind"] == "wrapper":
            text = re.sub(r"distributionSha256Sum=[a-f0-9]{64}",
                          "distributionSha256Sum=" + item["checksum"], text)
            data = json.loads(gh_client.api(f"repos/gradle/gradle/contents/{JAR}?ref=v{v}"))
            require(data["encoding"] == "base64", "unexpected wrapper response")
            jar = base64.b64decode(data["content"])
            require(hashlib.sha256(jar).hexdigest() == item["wrapperChecksum"], "bad wrapper")
            (root / JAR).write_bytes(jar)
            files.add(JAR)
        path.write_text(text)
        files.add(item["path"])
    return files


def apply(root, items, cutoff, state, command, config):
    xml = root / XML
    old = inventory(xml)
    files = edit_pins(root, items) | {XML}

    state.mkdir()
    expected = {name: (root / name).read_bytes() for name in files - {XML}}
    (state / "baseline.xml").write_bytes(xml.read_bytes())
    known = {gav for gav, _ in old}
    (state / "known").write_text("\n".join(sorted(known)))
    env = dict(AGE_STATE=str(state), AGE_CUTOFF=str(cutoff), AGE_PYTHON=sys.executable,
               AGE_HANDLER=str(Path(__file__).resolve()))
    gradle = ["./gradlew", "--no-configuration-cache", "--no-daemon", "--console=plain"]
    # Warm Gradle caches otherwise omit parent POMs and imported BOM metadata.
    # Generate from scratch so retired artifacts don't stay trusted.
    xml.unlink()
    command(gradle + ["-I", str(Path(__file__).with_name("guard.gradle").resolve()),
                      "--refresh-dependencies", "--write-verification-metadata", "sha256", "help"], root, env)
    require(not (state / "blocked").exists(), "blocked Gradle component")
    new = inventory(xml)
    ids = {gav for gav, _ in new}
    resolved = set((state / "resolved").read_text().split())
    require(resolved and resolved <= ids, f"unverified Gradle components: {resolved - ids}")
    for item in items:
        if item["kind"] != "wrapper":
            require(item["name"] + ":" + item["latest"] in ids, "requested version not resolved: " + item["id"])
    checks = delta(old, new, cutoff)
    expected[XML] = xml.read_bytes()
    command(gradle + ["--dependency-verification", "strict", "--dry-run", *config["tasks"]], root, {})
    for name, content in expected.items():
        require((root / name).read_bytes() == content, f"Gradle modified verified input {name}")
    return files, dict(components=len(ids), artifacts=len(new), added=sorted(ids - known),
                       removed=sorted(known - ids), evidence=checks)


def classpath(state, cutoff):
    old = inventory(state / "baseline.xml")
    jars = json.loads((state / "classpath.json").read_text())
    new = {}
    for gav, filename in jars:
        path = Path(filename)
        with path.open("rb") as jar:
            new[gav, path.name] = hashlib.file_digest(jar, "sha256").hexdigest()
    return delta(old, new, cutoff)


if __name__ == "__main__":
    state = Path(os.environ["AGE_STATE"])
    cutoff = float(os.environ["AGE_CUTOFF"])
    if sys.argv[1:] == ["--classpath"]:
        rows = classpath(state, cutoff)
    else:
        rows = parallel(lambda gav: evidence((gav, None), cutoff), sys.argv[1:])
    with (state / "checks.jsonl").open("a") as log:
        for row in rows:
            print(json.dumps(row), file=log)
