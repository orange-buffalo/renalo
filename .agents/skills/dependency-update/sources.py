"""Offline coverage hints, independent of registry lookups and version selection."""
from fnmatch import fnmatchcase
import hashlib
import json
from pathlib import Path
import re

import gradle
import indirect
import pins
import pypi
import registry


MANIFESTS = {
    "JavaScript": "package.json bun.lock bun.lockb package-lock.json npm-shrinkwrap.json "
                  "yarn.lock pnpm-lock.yaml pnpm-workspace.yaml deno.json* deno.lock",
    "Gradle": "*.gradle *.gradle.kts *.versions.toml gradle-wrapper.properties gradle.lockfile",
    "JVM": "pom.xml maven-wrapper.properties build.sbt deps.edn",
    "Python": "*requirements*.txt *requirements*.in *requirements*.lock constraints*.txt pyproject.toml setup.py setup.cfg "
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
    if "python" in policy:
        files = pypi.paths(policy["python"])
        paths.update(files)
        paths.update(files.values())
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


def google_repositories(text):
    """Only opt in when both plugin and library resolution match our lookup order."""
    code = re.sub(r"(?m)^[ \t]*//.*$", "", text)
    # Allow a single-line, non-interpolated validation pattern, never a
    # multiline string which could contain an entire fake repository block.
    code = re.sub(r'\bRegex\("""(?:[^"$\r\n]|\$(?![\w{`]))*"""\)', "Regex()", code)
    if "/*" in code or '"""' in code:
        return False
    common = r"repositories\s*\{\s*google\(\)\s*mavenCentral\(\)\s*"
    return (re.search(r"(?m)^\s*pluginManagement\s*\{\s*" + common + r"gradlePluginPortal\(\)\s*\}\s*\}", code)
            and re.search(r"(?m)^\s*dependencyResolutionManagement\s*\{\s*"
                          r"repositoriesMode\.set\(RepositoriesMode\.FAIL_ON_PROJECT_REPOS\)\s*"
                          + common + r"\}\s*\}", code)
            and len(re.findall(r"\brepositories(?:Mode)?\b", code)) == 3
            and len(re.findall(r"\b(?:google|mavenCentral|gradlePluginPortal)\s*\(", code)) == 5)


def locked_install(line, previous, locks):
    # Only accept the lock copied into the working directory immediately before install.
    copy = re.fullmatch(r"COPY\s+([\w./-]+)\s+\./", previous)
    if not copy or copy[1] not in locks:
        return False
    words = line.split()
    flags = words[3:-2]
    return (words[:3] == ["RUN", "pip", "install"] and words[-2:] == ["-r", Path(copy[1]).name]
            and {"--require-hashes", "--only-binary=:all:"} <= set(flags)
            <= {"--require-hashes", "--only-binary=:all:", "--disable-pip-version-check", "--no-cache-dir"})


def docker_consumer(line, prior, refs):
    # One simple command; never infer which word is the image after unknown options.
    value = r'"[\w$=:@/.-]+"'
    match = re.fullmatch(r'docker run\s+(?P<options>(?:(?:--rm|-d|--pull=never|'
                         rf'(?:--network|--name|-e)\s+{value})\s+)*)'
                         r'(?:"\$(?P<var>\w+)"|(?P<tag>[\w./:-]+))(?:\s+>/dev/null)?', line)
    if not match:
        return False
    if match["var"]:
        name = re.escape(match["var"])
        assignments = [s for s in prior if re.search(rf"\b{name}\s*\+?=", s)]
        if len(assignments) == 1 and re.fullmatch(rf"""{name}='([^']+)'""", assignments[0]):
            return assignments[0].split("'")[1] in refs
    elif "--pull=never" in match["options"].split():
        build = rf"docker build --target [\w-]+ -t {re.escape(match['tag'])} \."
        return any(re.fullmatch(build, s) for s in prior)
    return False


def inspect(root, files, policy, report, sdk_lines=None):
    configured = inputs(policy)
    locks = set(pypi.paths(policy["python"]).values()) if "python" in policy else set()
    google = policy.get("gradle", {}).get("googleMaven") is True
    google_found = False
    bun_manifests = {str(Path(p) / "package.json") for p in policy.get("bun", [])}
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
        registry_config = name in (".npmrc", ".yarnrc.yml") or (locks and name in ("pip.ini", "pip.conf", "uv.toml"))
        if registry_config:
            record(report, path, "registry configuration")
        python = file.suffix == ".py" and not path.startswith(".agents/skills/dependency-update/")
        scan_text = (kind in ("container", "Gradle", "GitHub Actions", "automation") or path in configured
                     or images or python or name.endswith(".user.js")
                     or name in ("gradle.properties", "testcontainers.properties", "bunfig.toml", "Makefile")
                     or file.suffix in (".sh", ".bash", ".java", ".kt", ".yml", ".yaml", ".mdx"))
        if not (scan_text or kind or registry_config):
            continue
        try:
            if not file.is_file() or file.resolve(strict=True) != file.absolute():
                record(report, path, "unreadable or linked input")
                continue
            if not scan_text:
                # Check access without parsing an unsupported lockfile as a script.
                with file.open("rb") as manifest:
                    manifest.read(1)
                continue
            text = file.read_text(errors="replace")
        except (OSError, RuntimeError):
            record(report, path, "unreadable or linked input")
            continue
        if python:
            if path not in policy.get("androidArchives", []) and registry.SDK + "/" in text:
                record(report, path, "unconfigured Android SDK installer")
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
            if "packageManager" in manifest and not (path in bun_manifests and pins.bun_manager(manifest)):
                record(report, path, "package.json packageManager")
            if "engines" in manifest:
                engines = manifest["engines"]
                runtime = next(iter(engines)) if isinstance(engines, dict) and len(engines) == 1 else None
                if (runtime in ("node", "bun") and isinstance(engines[runtime], str)
                        and re.fullmatch(">=" + pins.TRIPLE, engines[runtime])):
                    report.setdefault("acceptedSources", []).append(
                        dict(path=path, source=f"{runtime.title()} compatibility minimum {engines[runtime]}"))
                else:
                    record(report, path, "package.json engines")
            for key in ("workspaces", "overrides", "peerDependencies", "resolutions",
                        "patchedDependencies", "bundledDependencies"):
                if manifest.get(key):
                    record(report, path, "package.json " + key)
        if name in ("bun.lock", "bun.lockb"):
            continue
        stages = {"scratch"}
        lines = text.splitlines()
        if google and path == "settings.gradle.kts" and path in configured:
            google_found = google_repositories(text)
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

            if locks and re.search(r"\b(?:PIP|UV)_(?:(?:EXTRA_)?INDEX(?:_URL)?|FIND_LINKS|CONFIG_FILE|NO_INDEX)\b"
                                   r"|--(?:extra-index-url|index-url|find-links|no-index|trusted-host)\b", line):
                gap("registry configuration")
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
                if google and path != "settings.gradle.kts" and re.search(
                        r"\b(?:repositories\b|(?:mavenCentral|gradlePluginPortal)\s*\()", line):
                    gap("additional Gradle repository")
                if (re.search(r"\b(?:(?:maven|ivy)\s*[{(]|mavenLocal\(|google\s*\(|flatDir|jcenter\()", line)
                        and not (google_found and path == "settings.gradle.kts" and line == "google()")):
                    gap("additional Gradle repository")
                if (re.search(r"\b(?:alias|includeBuild)\(|\blibs\.", line)
                        or (re.search(r"\b(?:files|fileTree)\(", line) and not task_files(lines, number, line))
                        or (re.match(r"^kotlin\(.+\)\s+version", line) and not re.fullmatch(gradle.PLUGIN, line))):
                    gap("indirect Gradle declaration")
                if re.match(r"\w*(?:implementation|api|runtimeOnly|compileOnly|kapt|classpath|annotationProcessor)\(",
                            line, re.I) and not (re.match(gradle.MODULE, line)
                                                 or re.match(r'^\w+\((?:platform\()?"[\w.-]+:[\w.-]+"\)', line)):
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
            if (kind == "container" or file.suffix in (".sh", ".bash")) and line.endswith("\\"):
                continued = number
                while continued < len(lines) and lines[continued - 1].endswith("\\"):
                    continued += 1
                line = " ".join(s.strip().removesuffix("\\") for s in lines[number - 1:continued])
            if INSTALL.search(line) or OS_SOURCE.search(line):
                if number in (sdk_lines or {}).get(path, ()):
                    continue
                if kind == "container" and number > 1 and locked_install(line, lines[number - 2].strip(), locks):
                    continue
                if file.suffix in (".sh", ".bash") and line.startswith("docker run ") and docker_consumer(
                        line, lines[:number - 1], set(image_refs(path, text, images))):
                    continue
                if workflow and line == "curl -fsSL 'https://get.sdkman.io?ci=true' | bash":
                    accepted("Unpinned SDKMAN CI installer")
                elif not (workflow and line.startswith(("gh release download 'jdk-", "gh release download 'bun-v"))):
                    hint = install_hint(line, lines[number - 2].strip() if number > 1 else "")
                    if hint == "external install or download":
                        gap(hint)
                    elif hint:
                        accepted(hint)
    if google and not google_found:
        record(report, "settings.gradle.kts", "additional Gradle repository")
    if helpers:
        digest = hashlib.sha256(json.dumps(selectors).encode()).hexdigest()
        if helpers.get("selectors") != digest:
            report.setdefault("selectorReview", []).append(dict(
                path=".agents/dependencies.json", source="Refresh Testcontainers helper list",
                fingerprint=digest, inputs=sorted({path for path, _ in selectors})))
