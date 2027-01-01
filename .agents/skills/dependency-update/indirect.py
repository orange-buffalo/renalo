"""Checks for selectors outside package manifests. Never execute project code."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess

import pins
from registry import timestamp

TESTCONTAINERS_CALL = r"""^(?!(?:platform|enforcedPlatform)\s*\()\w+\s*\(\s*(["'])org\.testcontainers:testcontainers"""
TESTCONTAINERS_CORE = re.compile(TESTCONTAINERS_CALL + r"""(?=[:'"])""")
TESTCONTAINERS = re.compile(
    TESTCONTAINERS_CALL + r"(?:-(?!(?:bom|platform):)[a-z0-9]+(?:-[a-z0-9]+)*(?=:2\.))?"
    r":(?P<version>\d+\.\d+\.\d+)\1\s*\)")
HELPER_KEYS = {"alpine": "tinyimage.container.image", "alpine/socat": "socat.container.image",
               "testcontainers/ryuk": "ryuk.container.image", "testcontainers/sshd": "sshd.container.image"}
KOTLIN_TOKEN = re.compile(r'''"""|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//|/\*|[{}]''')
COMMENT_TOKEN = re.compile(r"/\*|\*/")
NATIVE_TASK = re.compile(r"\s*tasks\.dockerfileNative\s*\{")
HELPER_INPUT = re.compile(
    r"\b(?:[A-Z]\w*Container|Testcontainers\.|DockerImageName|ImageNameSubstitutor|withExposedService|"
    r"withLocalCompose|withDockerImageName|setDockerImageName|exposeHostPorts)\b|"
    r"org\.testcontainers[.:]|TESTCONTAINERS_|(?:ryuk|socat|tinyimage|sshd)\.container\.image|"
    r"hub\.image\.name\.prefix|image\.substitutor")


def helper_inputs(path, lines):
    """Fingerprint selection sites, not surrounding tests or unrelated package versions."""
    depth = 0
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith(("#", "//")) or TESTCONTAINERS_CORE.match(line):
            continue
        if Path(path).name == "testcontainers.properties":
            yield path, line
        elif depth or HELPER_INPUT.search(line):
            yield path, line
            code = re.sub(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//.*''', "", line)
            depth = max(0, depth + code.count("(") - code.count(")"))


def native_lines(lines):
    """Track literal task blocks without counting braces in strings or comments."""
    depth = comments = 0
    multiline = False
    for number, raw in enumerate(lines, 1):
        opening = NATIVE_TASK.match(raw) if not comments and not multiline else None
        inside = depth or opening
        content = []
        pos = 0
        while pos < len(raw):
            if comments:
                match = COMMENT_TOKEN.search(raw, pos)
                if not match:
                    break
                comments += 1 if match[0] == "/*" else -1
                pos = match.end()
            elif multiline:
                end = raw.find('"""', pos)
                if end < 0:
                    content.append(raw[pos:])
                    break
                multiline = False
                content.append(raw[pos:end + 3])
                pos = end + 3
            else:
                match = KOTLIN_TOKEN.search(raw, pos)
                if not match:
                    content.append(raw[pos:])
                    break
                content.append(raw[pos:match.start()])
                if match[0] == "//":
                    break
                pos = match.end()
                comments = int(match[0] == "/*")
                if not comments:
                    content.append(match[0])
                multiline = match[0] == '"""'
                if match[0] == "{" and (depth or opening and opening.end() == pos):
                    depth += 1
                elif match[0] == "}" and depth:
                    depth -= 1
        if inside and (code := "".join(content).strip()):
            yield number, code


def local_script(root, repo, url):
    """A same-project @require must name the exact tracked script at an ancestor."""
    if not repo:
        return False
    match = re.fullmatch(r"https://raw\.githubusercontent\.com/" + re.escape(repo)
                         + rf"/({pins.SHA})/([\w./-]+\.js)", url)
    if not match:
        return False
    sha, path = match.groups()
    file = root / path
    if path.startswith("/") or any(part in ("", ".", "..") for part in path.split("/")):
        return False
    try:
        if file.resolve() != file or not file.is_file():
            return False

        def git(*args):
            return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=root,
                                           env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
                                           stderr=subprocess.DEVNULL, timeout=15)

        git("merge-base", "--is-ancestor", sha, "HEAD")
        entry = git("ls-tree", sha, "--", path)
        return (entry.startswith((b"100644 blob ", b"100755 blob "))
                and git("rev-parse", sha + ":" + path) == git("rev-parse", ":" + path)
                == git("hash-object", "--no-filters", "--", path))
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False


JVM_NON_CODE = re.compile(r'''//[^\n]*|/\*[\s\S]*?\*/|"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"''' + r"|'(?:\\.|[^'\\\n])*'")


def exposed_services(lines):
    """File-level Compose evidence, without counting calls in strings or comments."""
    if not any("withExposedService" in line for line in lines):
        return set()
    text = "\n".join(lines)
    code = JVM_NON_CODE.sub(lambda m: " " + "\n" * m[0].count("\n"), text)
    package = "org.testcontainers.containers."
    imports = re.findall(r"(?m)^[ \t]*import\s+([\w.*]+)(?:[ \t]+as\s+(\w+))?", code)
    explicit = any(name == package + "ComposeContainer" for name, _ in imports)
    wildcard = (package + "*", "") in imports
    shadowed = any((alias or name.split(".")[-1]) == "ComposeContainer" for name, alias in imports)
    if not (explicit or re.search(r"(?<![\w.])org\.testcontainers\.containers\.ComposeContainer\b", code)
            or (wildcard and not shadowed and re.search(r"(?<![\w.])ComposeContainer\b", code))):
        return set()
    return {code.count("\n", 0, call.start()) + 1
            for call in re.finditer(r"\.\s*withExposedService\s*\(", code)}


def inspect(root, path, lines, policy, report):
    """Return the lines handled as known helper overrides, including edits needing correction."""
    suffix = Path(path).suffix
    delivery = policy.get("delivery", {})
    config = delivery.get("testcontainers", {})
    helpers = {ref.partition(":")[0]: ref for ref in config.get("images", [])}
    overrides = {key: name for name, key in HELPER_KEYS.items() if name in helpers}
    handled = set()
    seen = set()
    reviews = {}
    header = False
    gradle_file = path.endswith((".gradle", ".gradle.kts"))
    native = dict(native_lines(lines)) if gradle_file else {}
    compose = exposed_services(lines) if suffix in (".java", ".kt") else set()

    def record(key, label):
        report.setdefault(key, []).append(dict(path=path, line=number, source=label))

    def review(key, declaration):
        reviews.setdefault(key, []).append((number, declaration))

    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if path.endswith(".user.js"):
            if line == "// ==UserScript==":
                header = True
            elif line == "// ==/UserScript==":
                header = False
            elif header and (match := re.match(r"//\s*@require\s+(.+)", line)):
                if local_script(root, policy.get("gate", {}).get("repo"), match[1]):
                    record("checkedSources", "Userscript matches the pinned project blob")
                else:
                    record("extensionsNeeded", "Unverified userscript @require")
            continue
        if not line or line.startswith(("#", "//")):
            continue
        if gradle_file:
            pin = TESTCONTAINERS.match(line)
            if pin or TESTCONTAINERS_CORE.match(line):
                if (pin and pin["version"] == config.get("version")
                        and {"testcontainers/ryuk", "alpine"} <= helpers.keys()):
                    record("checkedSources", "Testcontainers helper list matches library version")
                else:
                    review("testcontainers-helpers", line)
            code = native.get(number, line)
            if number in native and NATIVE_TASK.match(code):
                record("acceptedSources", "Micronaut-selected native image defaults")
            if re.search(r"\b(?:graalImage|baseImage)\b", code) or (
                    number in native and re.search(r"\bfrom\s*\(", code)):
                if not (re.fullmatch(rf'graalImage\.set\("{re.escape(pins.GRAAL)}@{pins.DIGEST}"\)', code)
                        and any(s["path"] == path and s["name"] == pins.GRAAL for s in delivery.get("images", []))):
                    review("native-images", code)
        if number in compose:
            if "alpine/socat" in helpers:
                record("checkedSources", "Compose forwarder in helper list")
            else:
                review("compose-forwarder", line)
        if Path(path).name == "testcontainers.properties" and re.match(
                r"[\w.-]+\.container\.image\b|image\.substitutor\b|hub\.image\.name\.prefix\b", line):
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip()
            name = overrides.get(key)
            if name and re.fullmatch(rf"{re.escape(name)}:{pins.HELPERS.get(name, pins.SEMVER)}"
                                     rf"(?:@{pins.DIGEST})?", value):
                handled.add(number)
                if key in seen:
                    record("selectorReview", "Remove duplicate Testcontainers overrides")
                elif "@" in value:
                    record("selectorReview", "Verify the digest in the helper list. Use name:tag only in properties")
                elif value != helpers[name].partition("@")[0]:
                    record("selectorReview", "Reconcile the helper tag with the reviewed update and tracking list")
                else:
                    record("checkedSources", "Testcontainers override matches helper tag")
                seen.add(key)
            else:
                record("extensionsNeeded", "Check Testcontainers override against the helper list")
        if re.search(r"(?<![\w:])jdbc:tc:", line):
            match = re.fullmatch(r"""url:\s*(['"]?)jdbc:tc:postgresql:(\d+\.\d+):///[A-Za-z0-9_-]+\1""", line)
            if match and path in delivery.get("postgresJdbc", []):
                report.setdefault("jdbcSelectors", []).append(dict(path=path, line=number, tag=match[2]))
            else:
                record("extensionsNeeded", "Unconfigured or unsupported Testcontainers JDBC image")
    for kind, entries in reviews.items():
        declarations = [value for _, value in entries]
        digest = hashlib.sha256(json.dumps(declarations).encode()).hexdigest()
        finding = dict(path=path, source=kind, line=entries[0][0], fingerprint=digest)
        baseline = policy.get("reviewedSources", {}).get(path, {}).get(kind, {})
        if (baseline.get("fingerprint") == digest and isinstance(baseline.get("check"), str)
                and baseline["check"].strip()):
            report.setdefault("manualSources", []).append(finding)
        else:
            report.setdefault("extensionsNeeded", []).append(finding)
    return handled


def align_jdbc(policy, items, report):
    paths = policy.get("delivery", {}).get("postgresJdbc", [])
    if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
        raise ValueError("expected a list of JDBC selector paths")
    pg = next((item for item in items if item["id"] == "image:postgres"), None)
    selectors = report.pop("jdbcSelectors", [])
    for path in paths:
        matches = [i for i in selectors if i["path"] == path]
        if not pg or len(matches) != 1 or matches[0]["tag"] != pg["current"]:
            report.setdefault("extensionsNeeded", []).append(
                dict(path=path, source="Expected one JDBC selector matching image:postgres"))
        else:
            report.setdefault("checkedSources", []).append(
                dict(**matches[0], source="JDBC tag matches image:postgres"))
    if pg and paths:
        pg["jdbc"] = True


def check_jdbc(item, cutoff):
    """Check the installed tag too, even when the highest release is a new major."""
    try:
        tag = pins.hub_tag("library/postgres", item["current"])
        item["jdbcTag"] = tag
        if item["status"] == "unknown":
            return
        if tag["identity"] != item["pinned"] or timestamp(tag["published"]) > cutoff:
            item.update(status="audit", reason="JDBC tag digest changed or is still cooling")
        elif item["status"] == "ready":
            item.update(status="audit", reason="update JDBC and pinned images together")
    except (OSError, http.client.IncompleteRead, ValueError, TypeError, KeyError):
        item.update(status="unknown", reason="missing JDBC tag evidence")
