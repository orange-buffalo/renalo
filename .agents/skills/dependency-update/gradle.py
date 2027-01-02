"""Kotlin DSL literal pins, Gradle's native strict SHA-256 inventory and age gate."""
import base64
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

import gh_client
from indirect import JVM_NON_CODE
from registry import androidx_preview, artifact_date, maven_scheme, parallel, require, timestamp

XML = "gradle/verification-metadata.xml"
WRAPPER = "gradle/wrapper/gradle-wrapper.properties"
JAR = "gradle/wrapper/gradle-wrapper.jar"
VERSION = r"(\d+(?:\.\d+){1,3})"
MODULE = r'^[ \t]*\w+\((?:platform\()?"([\w.-]+:[\w.-]+):([^"\r\n]+)"\)'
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


def mask_gradle(match):
    """Hide comments and example blocks without shifting literal edit offsets."""
    value = match[0]
    if value.startswith(("//", "/*", '"""')):
        return re.sub(r"[^\n]", " ", value)
    return value


def declarations(root, path):
    text = (root / path).read_text()
    code = JVM_NON_CODE.sub(lambda m: " " + "\n" * m[0].count("\n"), text)
    text = JVM_NON_CODE.sub(mask_gradle, text)
    for raw, line in zip(text.split("\n"), code.split("\n"), strict=True):
        if re.search(r"\b(?:buildToolsVersion|setBuildToolsVersion)\b", line):
            match = re.fullmatch(r'\s*(?:android\.)?buildToolsVersion\s*=\s*"(\d+\.\d+\.\d+)"\s*;?\s*(?://.*)?', raw)
            require(match, "expected literal Android buildToolsVersion")
            yield "sdk", "android-build-tools", match[1], path, None
    patterns = {
        "plugin": PLUGIN,
        "maven": MODULE,
        "micronaut": r'^\s*(micronaut)\s*\{\s*version\("' + VERSION + r'"\)',
        "ktlint": r'^\s*(ktlint)\s*\{\s*version\.set\("' + VERSION + r'"\)',
        "jacoco": r'^\s*(jacoco)\s*\{\s*toolVersion\s*=\s*"' + VERSION + r'"\s*;?\s*\}',
        "jacocoDirect": r'^[ \t]*(jacoco)\s*\.\s*toolVersion\s*=\s*"' + VERSION + r'"[ \t]*;?[ \t]*(?://.*)?$',
    }
    for direct in re.finditer(r"^[ \t]*jacoco\s*\.\s*toolVersion\b.*$", text, re.M):
        require(re.fullmatch(patterns["jacocoDirect"], direct[0]), "unsupported JaCoCo version")
    for block in re.finditer(r"^[ \t]*jacoco\s*\{[^}]*\}?", text, re.M):
        if re.search(r"\btoolVersion\b", block[0]):
            require(re.fullmatch(patterns["jacoco"], block[0]), "unsupported JaCoCo version")
    for block in re.finditer(r"^[ \t]*ktlint\s*\{([^{}]*)", text, re.M):
        setters = re.findall(r"\bversion\s*(?:\.\s*set\b|=)", block[1])
        if setters:
            require(len(setters) == 1 and re.match(patterns["ktlint"], block[0]),
                    "unsupported ktlint version")
    for kind, pattern in patterns.items():
        for match in re.finditer(pattern, text, re.M):
            name, current = match[1], match[match.re.groups]
            if kind == "maven":
                require(re.fullmatch(maven_scheme(name, current), current) or androidx_preview(name, current),
                        f"unsupported Gradle version in {path}")
            elif kind == "plugin":
                if match[0].lstrip().startswith("kotlin("):
                    name = "org.jetbrains.kotlin." + name
                name = f"{name}:{name}.gradle.plugin"
            elif kind == "micronaut":
                name = PLATFORM
            elif kind == "ktlint":
                name = "com.pinterest.ktlint:ktlint-cli"
            elif kind in ("jacoco", "jacocoDirect"):
                name = "org.jacoco:org.jacoco.agent"
            yield ("maven" if kind in ("ktlint", "jacoco", "jacocoDirect") else kind), name, current, path, match.start(match.re.groups)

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


def scan(root, config, check_file=nullcontext):
    sdk = None
    for path in config["files"]:
        with check_file(path):
            found = {}
            for kind, name, current, source, offset in declarations(root, path):
                if kind == "sdk":
                    if sdk is None:
                        sdk = dict(id="tool:" + name, kind=kind, name=name, current=current,
                                   paths=[], agentEdit=True)
                    require(source not in sdk["paths"], "duplicate Android buildToolsVersion")
                    require(current == sdk["current"], "inconsistent Android buildToolsVersion")
                    sdk["paths"].append(source)
                    continue
                key = f"{kind}:{name}"
                if key in found:
                    item = found[key]
                    require(kind == "maven" and item["current"] == current,
                            f"inconsistent or repeated Gradle pin: {key}")
                    item.setdefault("otherOffsets", []).append(offset)
                else:
                    found[key] = dict(kind=kind, name=name, current=current, path=source, id=key, offset=offset)
        yield from found.values()
    if sdk is not None:
        yield sdk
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


def evidence(key, cutoff, google=False, plugins=(), digest=None, hashes=None):
    gav, filename = key
    coord, v = gav.rsplit(":", 1)
    require("snapshot" not in v.lower(), f"mutable snapshot: {gav}")
    plugin = coord.endswith(".gradle.plugin") or (google and gav in plugins)
    module = coord.split(":")[1] + "-" + v + ".module"
    row = artifact_date(coord, v, filename, portal=plugin, google=google, digest=digest if google else None,
                        module_digest=hashes.get((gav, module)) if google and hashes else None)
    require(timestamp(row["published"]) <= cutoff, f"cooling {row}")
    return row


def delta(old, new, cutoff, google=False, plugins=()):
    for key in old.keys() & new.keys():
        require(old[key] == new[key], f"Gradle hash changed: {key}")
    return parallel(lambda key: evidence(key, cutoff, google, plugins, new[key], new),
                    sorted(new.keys() - old.keys()))


def edit_pins(root, items):
    require(not any(item.get("agentEdit") for item in items), "agent-led Gradle change required")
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
    google = config.get("googleMaven") is True
    env = dict(AGE_STATE=str(state), AGE_CUTOFF=str(cutoff), AGE_PYTHON=sys.executable,
               AGE_GOOGLE_MAVEN="1" if google else "0",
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
    checks = delta(old, new, cutoff, google, plugin_components(state))
    expected[XML] = xml.read_bytes()
    command(gradle + ["--dependency-verification", "strict", "--dry-run", *config["tasks"]], root, {})
    for name, content in expected.items():
        require((root / name).read_bytes() == content, f"Gradle modified verified input {name}")
    return files, dict(components=len(ids), artifacts=len(new), added=sorted(ids - known),
                       removed=sorted(known - ids), evidence=checks)


def plugin_components(state):
    path = state / "plugins"
    return set(path.read_text().split()) if path.exists() else set()


def classpath(state, cutoff, google=False):
    old = inventory(state / "baseline.xml")
    jars = json.loads((state / "classpath.json").read_text())
    new = {}
    for gav, filename in jars:
        path = Path(filename)
        with path.open("rb") as jar:
            new[gav, path.name] = hashlib.file_digest(jar, "sha256").hexdigest()
    return delta(old, new, cutoff, google, {gav for gav, _ in new})


if __name__ == "__main__":
    state = Path(os.environ["AGE_STATE"])
    cutoff = float(os.environ["AGE_CUTOFF"])
    google = os.environ["AGE_GOOGLE_MAVEN"] == "1"
    if sys.argv[1:] == ["--classpath"]:
        rows = classpath(state, cutoff, google)
    else:
        plugins = plugin_components(state)
        rows = parallel(lambda gav: evidence((gav, None), cutoff, google, plugins), sys.argv[1:])
    with (state / "checks.jsonl").open("a") as log:
        for row in rows:
            print(json.dumps(row), file=log)
