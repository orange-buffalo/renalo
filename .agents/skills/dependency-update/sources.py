"""Offline coverage hints, independent of registry lookups and version selection."""
from fnmatch import fnmatchcase
import hashlib
import json
from pathlib import Path
import re

import gradle
import indirect
import pins


MANIFESTS = {
    "JavaScript": "package.json bun.lock bun.lockb package-lock.json npm-shrinkwrap.json "
                  "yarn.lock pnpm-lock.yaml pnpm-workspace.yaml deno.json* deno.lock",
    "Gradle": "*.gradle *.gradle.kts *.versions.toml gradle-wrapper.properties gradle.lockfile",
    "JVM": "pom.xml maven-wrapper.properties build.sbt deps.edn",
    "Python": "requirements*.txt requirements*.in constraints*.txt pyproject.toml setup.py setup.cfg "
              "uv.lock Pipfile* poetry.lock pdm.lock environment.yml",
    "Go": "go.mod go.sum go.work",
    "Rust": "Cargo.toml Cargo.lock",
    "Ruby": "Gemfile* *.gemspec",
    "Dart": "pubspec.yaml pubspec.lock",
    "PHP": "composer.json composer.lock",
    ".NET": "*.csproj *.fsproj packages.lock.json Directory.Packages.props",
    "native packages": "conanfile.* vcpkg.json Package.swift Package.resolved Podfile*",
    "infrastructure": "*.tf .terraform.lock.hcl Chart.yaml Chart.lock flake.*",
    "toolchain": ".sdkmanrc .tool-versions .nvmrc .*-version mise.toml .mise.toml rust-toolchain*",
    "Git dependency": ".gitmodules",
    "automation": "action.yml action.yaml .gitlab-ci.yml Jenkinsfile",
    "container": "Dockerfile* *.Dockerfile *.dockerfile Containerfile* *compose*.yml *compose*.yaml",
    "unrecognized lockfile": "*.lock *.lockfile *.lock.json *-lock.*",
}
DISTRO = r"(?:apt(?:-get)?|dnf|microdnf|yum|apk)"
OS_SOURCE = re.compile(
    r"\b(?:add-apt-repository|apt-add-repository|apt-key|yum-config-manager|dnf config-manager)\b"
    r"|/etc/(?:apt/sources\.list|apk/repositories|yum\.repos\.d)"
    r"|--(?:repository|repofrompath|enablerepo|repositories-file)\b|Dir::Etc::source", re.I)
INSTALL = re.compile(r"\b(?:curl|wget|bunx|npx|gh release download|docker (?:pull|run)|"
                     r"(?:dpkg|rpm)\s+(?:[^;&|]*?\s+)?(?:--install|--unpack|--upgrade|--freshen|-[vh]*[iUF][vh]*)|"
                     rf"{DISTRO}\s+(?:[^;&|]*?\s+)?(?:install|add)|"
                     r"(?:pip3?|uv pip|npm|pnpm|yarn|bun|go|cargo)\s+(?:install|add|i|get))\b")
FROZEN_BUN = re.compile(
    r"(?:env\s+(?:-i\s+)?)?(?:(?:CI|NODE_ENV)=[\w.-]+\s+)*"
    r"bun\s+install\s+(?:--production\s+--frozen-lockfile|--frozen-lockfile(?:\s+--production)?)")
LOCAL_PROBE = re.compile(
    r"(?i:HEALTHCHECK)\s+(?:--[\w-]+=[\w.]+\s+)*(?i:CMD)\s+"
    r"curl\s+(?:(?:-[fsS]+|--fail|--silent|--show-error|--max-time\s+\d+)\s+)*"
    r"""(['"]?)https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::(?:\d+|\$PORT|\$\{PORT\}))?"""
    r"(?:/[\w./-]*)?\1(?:\s*\|\|\s*exit\s+1)?")
RUNNER = re.compile(r"ubuntu-\d{2}\.\d{2}(?:-arm)?|windows-\d{4}(?:-arm|-vs\d{4})?"
                    r"|macos-\d{2}(?:-intel|-large|-xlarge)?")
GENERIC_IMAGE = re.compile(
    r'''//[^\n]*|/\*[\s\S]*?\*/|"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|'''
    r'\bGenericContainer\s*(?:<[^()\n;]*>)?\s*\(\s*"([^"\n]+)"')


def image_refs(path, text, images):
    """Only accept the exact selectors extracted by the registry adapter."""
    for spec in images:
        try:
            item = pins.image(path, text, spec)
        except (ValueError, KeyError):
            continue  # The delivery adapter also reports malformed or ambiguous pins.
        tag = "" if item.get("digestOnly") or item["name"] == pins.GRAAL else (
            ":" + item["current"].replace("+", "_") + item["suffix"])
        yield item["name"] + tag + "@" + item["pinned"]


def record(report, path, source, line=None):
    gap = dict(path=path, source=source)
    if line:
        gap["line"] = line
    gaps = report.setdefault("extensionsNeeded", [])
    if gap not in gaps:
        gaps.append(gap)


def inputs(policy):
    paths = {str(Path(base) / file) for base in policy.get("bun", [])
             for file in ("package.json", "bun.lock")}
    config = policy.get("gradle", {})
    paths.update(config.get("files", []))
    if config.get("wrapper"):
        paths.add(gradle.WRAPPER)
    delivery = policy.get("delivery", {})
    paths.update(delivery.get("workflows", []))
    if delivery.get("sdkman"):
        paths.add(".sdkmanrc")
    return paths


def task_files(lines, number, line):
    # Gradle task inputs are not file-based dependency declarations.
    return (number > 1 and lines[number - 2].strip() == "inputs"
            and re.fullmatch(r'\.files\((?:[^()]|fileTree\("[\w./-]+"\))*\)', line))


def distro_install(command):
    flag = r"(?:-[qy]+|--yes|--assumeyes|--no-install-recommends|--no-cache|--update)"
    match = re.fullmatch(r"(?:sudo\s+)?(?:DEBIAN_FRONTEND=noninteractive\s+)?"
                         rf"({DISTRO})\s+(?:{flag}\s+)*(install|add)\s+(.+)", command)
    if not match or match[2] != ("add" if match[1] == "apk" else "install"):
        return False
    packages = [word for word in match[3].split() if not re.fullmatch(flag, word)]
    return bool(packages) and all(
        re.fullmatch(r"[a-zA-Z0-9][\w.+-]*(?::[\w-]+)?(?:=[\w.+:~-]+)?", word)
        and not word.lower().endswith((".deb", ".rpm", ".apk")) for word in packages)


def install_hint(command, previous):
    if OS_SOURCE.search(command):
        return "external install or download"
    if LOCAL_PROBE.fullmatch(command):
        return None
    # Only recognize a clean environment array immediately before its use.
    wrapper = re.fullmatch(r'(\w+)=\(env -i "PATH=\$PATH" "HOME=\$HOME"\)', previous)
    if wrapper:
        command = command.removeprefix('"${' + wrapper[1] + '[@]}" ')
    command = re.sub(r"^(?:(?i:RUN)|(?:-\s+)?run:)\s+", "", command)
    hint = None
    for part in re.split(r"&&|;", command):
        part = part.strip()
        if not INSTALL.search(part) or FROZEN_BUN.fullmatch(part):
            continue
        if not distro_install(part):
            return "external install or download"
        hint = "OS distribution packages"
    return hint


def inspect(root, files, policy, report):
    configured = inputs(policy)
    delivery = policy.get("delivery", {})
    helpers = delivery.get("testcontainers")
    selectors = []
    for path in sorted(files):
        file = root / path
        name = file.name
        workflow = path.startswith(".github/workflows/") and file.suffix in (".yaml", ".yml")
        kind = "GitHub Actions" if workflow else next((
            label for label, patterns in MANIFESTS.items()
            if any(fnmatchcase(name, pattern) for pattern in patterns.split())), None)
        images = [spec for spec in delivery.get("images", []) if spec["path"] == path]
        local = delivery.get("composeBuildOutputs", {}).get(path)
        if not (kind == "container" and "compose" in name and file.suffix in (".yml", ".yaml")
                and isinstance(local, str) and re.fullmatch("[A-Z_][A-Z0-9_]*", local)):
            local = None
        if kind and path not in configured and not (kind == "container" and (images or local)):
            record(report, path, kind)
        if name in (".npmrc", ".yarnrc.yml"):
            record(report, path, "registry configuration")
        if not (kind in ("container", "Gradle", "GitHub Actions", "automation") or path in configured or images
                or name in ("gradle.properties", "testcontainers.properties", "bunfig.toml", "Makefile")
                or name.endswith(".user.js")
                or file.suffix in (".sh", ".bash", ".java", ".kt", ".yml", ".yaml", ".mdx")):
            continue
        if file.is_symlink() or not file.is_file():
            record(report, path, "unreadable or linked input")
            continue
        try:
            text = file.read_text(errors="replace")
        except OSError:
            record(report, path, "unreadable or linked input")
            continue
        if name == "package.json":
            try:
                manifest = json.loads(text)
            except ValueError:
                record(report, path, "invalid manifest")
                continue
            if not isinstance(manifest, dict):
                record(report, path, "invalid manifest")
                continue
            for key in ("workspaces", "overrides", "peerDependencies", "resolutions", "packageManager",
                        "engines", "patchedDependencies", "bundledDependencies"):
                if manifest.get(key):
                    record(report, path, "package.json " + key)
        if name in ("bun.lock", "bun.lockb"):
            continue
        stages = {"scratch"}
        lines = text.splitlines()
        if file.suffix in (".java", ".kt", ".kts") and "GenericContainer" in text:
            tracked = set(image_refs(path, text, images))
            for match in GENERIC_IMAGE.finditer(text):
                if match[1] and match[1] not in tracked:
                    record(report, path, "unmanaged image", text.count("\n", 0, match.start()) + 1)
        if helpers and (file.suffix in (".java", ".kt", ".gradle", ".kts", ".sh", ".bash", ".properties")
                        or workflow):
            selectors.extend(indirect.helper_inputs(path, lines))
        helper_lines = indirect.inspect(root, path, lines, policy, report)
        if name.endswith(".user.js"):
            continue
        continued = 0
        for number, raw in enumerate(lines, 1):
            line = raw.strip()
            if not line or line.startswith(("#", "//")):
                continue

            def gap(label):
                record(report, path, label, number)

            def accepted(label):
                report.setdefault("acceptedSources", []).append(dict(path=path, line=number, source=label))

            if path == ".sdkmanrc" and not re.fullmatch(rf"java={pins.SDK}", raw):
                gap("unsupported SDKMAN entry")
            if (workflow or name in ("action.yml", "action.yaml")) and re.match(
                    r"""(?:-\s+)?(?:uses|'uses'|"uses")\s*:""", line):
                match = re.search(r"uses: +([\w.-]+/[\w.-]+)(?:/[\w.-]+)*@"
                                  rf"(?:{pins.SHA} # )?v{pins.SEMVER}$", line)
                if not match or match[1] not in delivery.get("actions", []) or path not in delivery.get("workflows", []):
                    gap("unconfigured or unsupported action")
            if workflow:
                tool = re.match(r"([\w-]+)-version:", line)
                if tool and not (tool[1] in ("java", "bun") and f"/setup-{tool[1]}@" in text):
                    gap("workflow toolchain")
                selector = re.match(r"""(?:runs-on|'runs-on'|"runs-on")\s*:\s*(.*)""", line)
                if selector:
                    value = re.split(r"\s+#", selector[1], maxsplit=1)[0]
                    literal = re.fullmatch(r"""(['"]?)([\w.-]+)\1""", value)
                    if literal and RUNNER.fullmatch(literal[2]):
                        report.setdefault("runnerLabels", []).append(
                            dict(path=path, line=number, label=literal[2]))
                    elif "-latest" in value:
                        gap("floating CI runner")
                    elif not literal or literal[2] != "self-hosted":
                        gap("unrecognized CI runner selector")
            if name == "gradle.properties" and re.match(r"org\.gradle\.java\.installations\.auto-download\s*=\s*true", line):
                gap("automatic JDK provisioning")
            if name == "bunfig.toml" and re.search(r"\b(?:registry|scopes)\b", line):
                gap("Bun registry override")
            if path in policy.get("gradle", {}).get("files", []):
                if re.search(r"\b(?:(?:maven|ivy)\s*[{(]|mavenLocal\(|google\(|flatDir|jcenter\()", line):
                    gap("additional Gradle repository")
                if (re.search(r"\b(?:alias|includeBuild)\(|\blibs\.", line)
                        or (re.search(r"\b(?:files|fileTree)\(", line) and not task_files(lines, number, line))
                        or (re.match(r"^kotlin\(.+\)\s+version", line) and not re.fullmatch(gradle.PLUGIN, line))):
                    gap("indirect Gradle declaration")
                if re.match(r"\w*(?:implementation|api|runtimeOnly|compileOnly|kapt|classpath|annotationProcessor)\(",
                            line, re.I) and not re.match(r'^\w+\((?:platform\()?"[\w.-]+:[\w.-]+(?::'
                                                        + gradle.VERSION + r')?"\)', line):
                    gap("computed Gradle dependency")
                if "com.microsoft.playwright.CLI" in line and '"install"' in text:
                    if re.search(r'^\s*\w+\("com\.microsoft\.playwright:playwright:'
                                 + gradle.VERSION + r'"\)', text, re.M):
                        accepted("Playwright-managed installation")
                    else:
                        gap("Missing Playwright package pin")
            stage = re.match(r"FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", line, re.I) \
                if kind == "container" else None
            if kind == "container":
                if "compose" in name and re.match(r"""(?:build|'build'|"build")\s*:""", line):
                    gap("unreviewed Compose build context")
                copy = re.search(r"^COPY\s+.*?--from=(\S+)", line, re.I)
                if copy and not copy[1].isdigit() and copy[1] not in stages:
                    gap("external COPY image")
                if re.match(r"ADD\s+.*(?:https?://|git@)", line, re.I):
                    gap("external ADD download")
            ref = re.match(r"""(?:image\s*[:=]|container:)\s*["']?([^"'\s]+)""", line)
            native_pin = (path.endswith((".gradle.kts", ".gradle")) and re.fullmatch(
                rf'graalImage\.set\("{re.escape(pins.GRAAL)}@{pins.DIGEST}"\)', line))
            if number not in helper_lines and not native_pin and (
                    stage or ref or "@sha256:" in line or "DockerImageName.parse(" in line):
                value = (stage or ref)[1] if stage or ref else line
                if local and line == "image: ${" + local + "}":
                    accepted("Local Compose build output")
                elif (value not in stages and not value.startswith("ghcr.io/" + policy.get("gate", {}).get("repo", "") + ":${")
                        and not any(re.search(r"(?<![\w./-])" + re.escape(spec["name"])
                                              + r"(?::[\w.-]+)?@" + pins.DIGEST, value) for spec in images)):
                    gap("unmanaged image")
                if stage and stage[2]:
                    stages.add(stage[2])
            if number <= continued or not (workflow or kind in ("container", "automation", "Gradle")
                    or file.suffix in (".sh", ".bash") or name in ("Makefile", "package.json")):
                continue
            if kind == "container" and line.endswith("\\"):
                continued = number
                while continued < len(lines) and lines[continued - 1].endswith("\\"):
                    continued += 1
                line = " ".join(s.strip().removesuffix("\\") for s in lines[number - 1:continued])
            if INSTALL.search(line) or OS_SOURCE.search(line):
                if workflow and line == "curl -fsSL 'https://get.sdkman.io?ci=true' | bash":
                    accepted("Unpinned SDKMAN CI installer")
                elif not (workflow and line.startswith(("gh release download 'jdk-", "gh release download 'bun-v"))):
                    hint = install_hint(line, lines[number - 2].strip() if number > 1 else "")
                    if hint == "external install or download":
                        gap(hint)
                    elif hint:
                        accepted(hint)
    if helpers:
        digest = hashlib.sha256(json.dumps(selectors).encode()).hexdigest()
        if helpers.get("selectors") != digest:
            report.setdefault("selectorReview", []).append(dict(
                path=".agents/dependencies.json", source="Refresh Testcontainers helper list",
                fingerprint=digest, inputs=sorted({path for path, _ in selectors})))
