"""Read literal SDK installer pins as data. Never run or extract an archive."""
import ast
import email.utils
import hashlib
import re
import urllib.request
import xml.etree.ElementTree as ET

import registry
from registry import SDK, numeric, require, utc


def selector(filename):
    if m := re.fullmatch(r"platform-([1-9]\d*)_r(\d+)\.zip", filename):
        return f"android-platform-{m[1]}", str(int(m[2])), f"platforms;android-{m[1]}"
    if m := re.fullmatch(r"build-tools_r(\d+(?:\.\d+){0,2})[-_]linux\.zip", filename):
        version = ".".join(map(str, (numeric(m[1]) + (0, 0))[:3]))
        return "android-build-tools", version, "build-tools;" + version
    if m := re.fullmatch(r"emulator-linux_x64-(\d+)\.zip", filename):
        return "android-emulator-linux-x64", m[1], "emulator"
    if m := re.fullmatch(r"platform-tools_r(\d+\.\d+\.\d+)-linux\.zip", filename):
        return "android-platform-tools-linux", m[1], "platform-tools"
    if m := re.fullmatch(r"sys-img/android/x86_64-([1-9]\d*)_r(\d+)\.zip", filename):
        return f"android-system-image-{m[1]}-x86_64", str(int(m[2])), f"system-images;android-{m[1]};default;x86_64"
    raise ValueError("unsupported Android SDK archive")


def extra_sources(tree, repo):
    """Report other URL literals and download commands in a configured installer."""
    allowed = {repo}
    for loop in ast.walk(tree):
        if not (isinstance(loop, ast.For) and isinstance(loop.iter, ast.Name) and loop.iter.id == "PACKAGES"
                and isinstance(loop.target, ast.Tuple) and len(loop.target.elts) == 3
                and isinstance(loop.target.elts[0], ast.Name)):
            continue
        for call in ast.walk(loop):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "run"
                    and len(call.args) == 7 and all(isinstance(arg, ast.Constant) for arg in call.args[:4])
                    and [arg.value for arg in call.args[:4]] == ["curl", "-fSL", "--proto", "=https"]
                    and isinstance(call.args[5], ast.Constant) and call.args[5].value == "-o"
                    and isinstance(call.args[6], ast.Name)):
                continue
            url = call.args[4]
            if (isinstance(url, ast.BinOp) and isinstance(url.op, ast.Add)
                    and isinstance(url.left, ast.Name) and url.left.id == "REPO"
                    and isinstance(url.right, ast.Name) and url.right.id == loop.target.elts[0].id):
                allowed.add(call.args[0])
                allowed.add(url.left)
    for node in ast.walk(tree):
        if node in allowed:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.search(r"https?://|\b(?:wget|curl|pip3?|sdkmanager)\b", node.value):
                yield node.lineno
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id == "REPO":
            yield node.lineno
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in (
                "urlopen", "urlretrieve", "download"):
            yield node.lineno


def python_pins(text, gaps):
    try:
        tree = ast.parse(text)
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("invalid SDK installer") from exc
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            values[node.targets[0].id] = node.value
    writes = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
              and isinstance(n.ctx, (ast.Store, ast.Del)) and n.id in ("REPO", "PACKAGES")]
    repo, packages = values.get("REPO"), values.get("PACKAGES")
    require(sorted(writes) == ["PACKAGES", "REPO"] and isinstance(repo, ast.Constant)
            and repo.value == SDK + "/" and isinstance(packages, ast.Tuple) and packages.elts,
            "expected official SDK repository and literal package tuple")
    gaps.update(extra_sources(tree, repo))
    for row in packages.elts:
        require(isinstance(row, ast.Tuple) and len(row.elts) == 3 and all(
            isinstance(v, ast.Constant) and isinstance(v.value, str) for v in row.elts),
            "expected literal SDK package triple")
        filename, digest, subdir = (v.value for v in row.elts)
        require(not subdir or all(re.fullmatch(r"[\w-]+", part) for part in subdir.split("/")),
                "invalid SDK destination")
        yield filename, digest


def shell_pins(text, handled):
    downloads, checks = {}, {}
    block = None
    strict = False
    for number, line in enumerate(text.splitlines(), 1):
        if block:
            if line == block:
                block = None
                continue
            row = re.fullmatch(r"([a-f0-9]{64})  (\$\w+/[\w.-]+)", line)
            require(row and row[2] in downloads and row[2] not in checks, "invalid SDK checksum entry")
            checks[row[2]] = row[1]
        elif match := re.fullmatch(r"sha256sum -c <<(\w+)", line.strip()):
            require(downloads and not checks, "unexpected checksum block")
            block = match[1]
        elif SDK + "/" in line and not line.lstrip().startswith("#"):
            match = re.fullmatch(r"curl -[fsSL]+ --proto '=https' " + re.escape(SDK) +
                                 r'/(\S+) -o "(\$\w+/[\w.-]+)"', line.strip())
            require(strict and not checks and match and "f" in line.split()[1] and match[2] not in downloads,
                    "unexpected or duplicate SDK download")
            downloads[match[2]] = match[1]
            handled.add(number)
        elif not checks and line.strip() and not line.lstrip().startswith("#"):
            # No conditional checks, disabled errexit or intervening use of unverified files.
            if not strict:
                require(line.strip() == "set -euo pipefail", "expected strict SDK shell")
                strict = True
            else:
                require(not downloads and re.fullmatch(
                    r''': "\$\{\w+:\?[ \w]+\}"|(?:mkdir -p|cd) "\$\w+"|\w+=\$\(mktemp -d\)'''
                    r'''|trap 'rm -r -- "\$\w+"' EXIT'''
                    r'''|\[\[ "\$\(uname -sm\)" == "Linux x86_64" \]\] \|\| \{ echo "[ \w]+" >&2; exit 1; \}''',
                    line.strip()), "unverified SDK installer sequence")
    require(downloads and not block and downloads.keys() == checks.keys(), "unpaired SDK checksums")
    return [(url, checks[path]) for path, url in downloads.items()]


def scan(root, files, policy, items, report):
    paths = policy.get("androidArchives", [])
    reviews = policy.get("androidInstallerReviews", {})
    require(isinstance(paths, list), "expected Android installer paths")
    require(isinstance(reviews, dict) and all(p in paths and p.endswith(".py") for p in reviews),
            "unexpected Android installer review")
    handled, seen = {}, set()
    for path in paths:
        file = root / path
        require(path in files and path not in seen and file.resolve() == file and file.is_file()
                and path.endswith((".py", ".sh", ".bash")), "invalid Android SDK installer path")
        seen.add(path)
        raw = file.read_bytes()
        text = raw.decode("utf-8")
        if path.endswith(".py"):
            gaps = set()
            rows = list(python_pins(text, gaps))
            # Syntax hints cannot prove the absence of dynamic URLs or that a
            # checksum mismatch stops execution. Bind the review to these bytes.
            if reviews.get(path) != hashlib.sha256(raw).hexdigest():
                report.setdefault("extensionsNeeded", []).append(
                    dict(path=path, source="Android installer: review downloads and checksum enforcement"))
            elif not gaps:
                report.setdefault("checkedSources", []).append(
                    dict(path=path, source="Android installer matches reviewed SHA-256"))
            for number in sorted(gaps):
                report.setdefault("extensionsNeeded", []).append(
                    dict(path=path, line=number, source="external install or download"))
        else:
            handled[path] = set()
            rows = shell_pins(text, handled[path])
        for filename, digest in rows:
            name, current, _ = selector(filename)
            require(re.fullmatch("[a-f0-9]{64}", digest), "invalid SDK archive digest")
            item = next((i for i in items if i["id"] == "tool:" + name), None)
            if not item:
                item = dict(id="tool:" + name, kind="sdk", name=name, current=current, paths=[], agentEdit=True)
                items.append(item)
            require(path not in item["paths"] and item["kind"] == "sdk" and item["current"] == current
                    and item.get("archive", filename) == filename and item.get("pinned", "sha256:" + digest)
                    == "sha256:" + digest, "inconsistent SDK pins")
            item.update(archive=filename, pinned="sha256:" + digest)
            item["paths"].append(path)
    return handled


def payload(archive, filename, latest, limit):
    url = f"{SDK}/{filename}"
    # Superseded packages may be absent from today's catalog. Their literal
    # URLs and repository-pinned SHA-256 are checked separately below.
    size = int(archive.findtext("size", "0")) if archive is not None else None
    require(size is None or 0 < size <= limit, "unexpected SDK archive size")
    sha1 = hashlib.sha1(usedforsecurity=False)
    sha256 = hashlib.sha256()
    with registry.HTTP.open(urllib.request.Request(url), timeout=90) as response:
        require(response.url == url, "unexpected SDK archive redirect")
        date = email.utils.parsedate_to_datetime(response.headers["Last-Modified"])
        if size is None:
            size = int(response.headers["Content-Length"])
            require(0 < size <= limit, "unexpected installed SDK archive size")
        remaining = size
        while remaining:
            chunk = response.read(min(remaining, 1024**2))
            require(chunk, "truncated SDK archive")
            sha1.update(chunk)
            sha256.update(chunk)
            remaining -= len(chunk)
        require(not response.read(1), "oversize SDK archive")
    require(date.tzinfo and (archive is None or sha1.hexdigest() == archive.findtext('checksum[@type="sha1"]')),
            "SDK archive verification failed")
    return dict(latest=latest, source=url, published=utc(date.timestamp()),
                identity="sha256:" + sha256.hexdigest())


def discover(item):
    result = latest_archive(item)
    filename = item["archive"]
    if result["source"] != f"{SDK}/{filename}":
        installed = payload(None, filename, item["current"], 2 * 1024**3)
        require(installed["identity"] == item["pinned"], "installed SDK archive changed")
        result["installedArchive"] = installed
    return result


def latest_archive(item):
    name, current, package = selector(item["archive"])
    if name == "android-build-tools":
        return registry.android_build_tools(current.split(".")[0])
    image = package.startswith("system-images;")
    prefix = "sys-img/android/" if image else ""
    index = prefix + "sys-img2-3.xml" if image else "repository2-3.xml"
    root = ET.fromstring(registry.request(f"{SDK}/{index}"))
    candidates = {}
    for node in root.findall("remotePackage"):
        if (node.get("path") != package or node.get("obsolete") == "true"
                or node.find("revision/preview") is not None or node.find('channelRef[@ref="channel-0"]') is None):
            continue
        revision = node.find("revision")
        require(revision is not None and revision.findtext("major"), "missing SDK revision")
        key = tuple(int(revision.findtext(k, "0")) for k in ("major", "minor", "micro"))
        require(key not in candidates, "ambiguous stable SDK revision")
        candidates[key] = node
    revision = max(candidates)
    host = "linux" if package in ("emulator", "platform-tools") else None
    archives = [a for a in candidates[revision].findall("archives/archive")
                if a.findtext("host-os") == host and a.findtext("host-arch") in (None, "x64", "x86_64")]
    require(len(archives) == 1, "ambiguous Android SDK archive")
    archive = archives[0].find("complete")
    require(archive is not None, "missing complete SDK archive")
    filename = prefix + archive.findtext("url", "")
    found, latest, target = selector(filename)
    require((found, target) == (name, package), "unexpected SDK archive path")
    # The emulator filename carries a build number, not its semantic SDK revision.
    if package != "emulator":
        require((numeric(latest) + (0, 0))[:3] == revision, "incorrect SDK revision")
    result = payload(archive, filename, latest, 2 * 1024**3)
    result["sdkRevision"] = ".".join(map(str, revision))
    return result
