"""Offline coverage hints, independent of registry lookups and version selection."""
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re

import gradle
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
INSTALL = re.compile(r"\b(?:curl|wget|bunx|npx|gh release download|docker (?:pull|run)|"
                      r"(?:apt(?:-get)?|dnf|yum|pip3?|uv pip|npm|pnpm|yarn|bun|go|cargo) "
                      r"(?:install|add|i|get)|apk add)\b")
RUNNER = re.compile(r"ubuntu-\d{2}\.\d{2}(?:-arm)?|windows-\d{4}(?:-arm|-vs\d{4})?"
                    r"|macos-\d{2}(?:-intel|-large|-xlarge)?")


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


def trusted_playwright(lines, number):
    """Only accept the pinned test CLI's Chromium shell, never a general download."""
    if number < 2:
        return False
    if [line.strip() for line in lines[number - 2:number + 1]] != [
            "classpath = sourceSets.test.get().runtimeClasspath",
            'mainClass.set("com.microsoft.playwright.CLI")',
            'args("install", "--only-shell", "chromium")']:
        return False
    return any(re.fullmatch(r'testImplementation\("com\.microsoft\.playwright:playwright:'
                            + gradle.VERSION + r'"\)', line.strip()) for line in lines)


def inspect(root, files, policy, report):
    configured = inputs(policy)
    delivery = policy.get("delivery", {})
    for path in sorted(files):
        file = root / path
        name = file.name
        workflow = path.startswith(".github/workflows/") and file.suffix in (".yaml", ".yml")
        kind = "GitHub Actions" if workflow else next((
            label for label, patterns in MANIFESTS.items()
            if any(fnmatchcase(name, pattern) for pattern in patterns.split())), None)
        images = [spec for spec in delivery.get("images", []) if spec["path"] == path]
        if kind and path not in configured and not (kind == "container" and images):
            record(report, path, kind)
        if name in (".npmrc", ".yarnrc.yml"):
            record(report, path, "registry configuration")
        if not (kind in ("container", "Gradle", "GitHub Actions", "automation") or path in configured or images
                or name in ("gradle.properties", "bunfig.toml", "Makefile")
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
            if workflow:
                if re.match(r"(?:-\s+)?uses\s*:", line):
                    match = re.search(r"uses: +([\w.-]+/[\w.-]+)(?:/[\w.-]+)*@"
                                      rf"(?:{pins.SHA} # )?v{pins.SEMVER}$", line)
                    if not match or match[1] not in delivery.get("actions", []):
                        gap("unconfigured or unsupported action")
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
                if re.search(r"\b(?:alias|files|fileTree|includeBuild)\(|\blibs\.|^kotlin\(.+\)\s+version", line):
                    gap("indirect Gradle declaration")
                if re.match(r"\w*(?:implementation|api|runtimeOnly|compileOnly|kapt|classpath|annotationProcessor)\(",
                            line, re.I) and not re.match(r'^\w+\((?:platform\()?"[\w.-]+:[\w.-]+(?::'
                                                        + gradle.VERSION + r')?"\)', line):
                    gap("computed Gradle dependency")
                if "com.microsoft.playwright.CLI" in line and '"install"' in text:
                    if trusted_playwright(lines, number):
                        accepted("Chromium headless shell via pinned Playwright Java")
                    else:
                        gap("Playwright browser download")
            stage = re.match(r"FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", line, re.I) \
                if kind == "container" else None
            if kind == "container":
                copy = re.search(r"^COPY\s+.*?--from=(\S+)", line, re.I)
                if copy and not copy[1].isdigit() and copy[1] not in stages:
                    gap("external COPY image")
                if re.match(r"ADD\s+.*(?:https?://|git@)", line, re.I):
                    gap("external ADD download")
            ref = re.match(r"""(?:image\s*[:=]|container:)\s*["']?([^"'\s]+)""", line)
            if stage or ref or "@sha256:" in line or "DockerImageName.parse(" in line:
                value = (stage or ref)[1] if stage or ref else line
                if (value not in stages and not value.startswith("ghcr.io/" + policy["gate"].get("repo", "") + ":${")
                        and not any(re.search(r"(?<![\w./-])" + re.escape(spec["name"])
                                              + r"(?::[\w.-]+)?@" + pins.DIGEST, value) for spec in images)):
                    gap("unmanaged image")
                if stage and stage[2]:
                    stages.add(stage[2])
            if (workflow or kind in ("container", "automation", "Gradle") or file.suffix in (".sh", ".bash")
                    or name in ("Makefile", "package.json")) and INSTALL.search(line):
                if workflow and line == "curl -fsSL 'https://get.sdkman.io?ci=true' | bash":
                    accepted("Unpinned SDKMAN CI installer")
                elif not (re.fullmatch(r"(?:RUN |run: )?bun install --frozen-lockfile", line)
                          or (workflow and line.startswith(("gh release download 'jdk-", "gh release download 'bun-v")))):
                    gap("external install or download")
