"""Literal GitHub Actions, Linux x64 tools and Docker Hub digest pins."""
import functools
import hashlib
import http.client
import json
import re
import urllib.parse

import gh_client
from gh_client import api
from registry import npm, numeric, request, require, timestamp, utc

KINDS = {"action", "tool", "image"}
HUB = "https://hub.docker.com/v2/repositories"
SEMVER = r"\d+\.\d+\.\d+"
TRIPLE = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"
UBUNTU = r"\d{2}\.(?:04|10)"
JDK = r"\d+\.\d+\.\d+(?:\.\d+)?\+\d+"
SDK = r"\d+(?:\.\d+){0,3}(?:\+\d+)?-tem"
CATALOG = "https://api.sdkman.io/2/candidates/java/linuxx64/versions/list?current=&installed="
SHA = r"[0-9a-f]{40}"
DIGEST = r"sha256:[0-9a-f]{64}"
GRAAL = "ghcr.io/graalvm/native-image-community"
GRAAL_TAG = r"(?:(\d+)i\d+-)?(\d+(?:\.\d+){2,4})-(ol\d+)"
HELPERS = {"alpine": r"\d+\.\d+(?:\.\d+)?", "testcontainers/ryuk": SEMVER,
           "alpine/socat": r"\d+\.\d+\.\d+\.\d+(?:-r\d+)?"}
MANIFESTS = ", ".join(("application/vnd.oci.image.index.v1+json",
                       "application/vnd.docker.distribution.manifest.list.v2+json",
                       "application/vnd.oci.image.manifest.v1+json",
                       "application/vnd.docker.distribution.manifest.v2+json"))
CI_ACTIONS = "orange-buffalo/ci-actions"
SHARED_BUN = CI_ACTIONS + "/setup-bun"
SHARED_JAVA = CI_ACTIONS + "/setup-java"


def version(text):
    if re.fullmatch(HELPERS["alpine/socat"], text) and "-r" in text:
        return numeric(text.replace("-r", "."))
    if text.endswith("-tem"):
        release, _, build = text[:-4].partition("+")
        parts = numeric(release)
        return (parts + (0,) * (4 - len(parts)), int(build or 0))
    if "+" in text:
        release, build = text.split("+")
        return (numeric(release), int(build))
    return numeric(text)


def single(pattern, text, label):
    matches = list(re.finditer(pattern, text, re.M))
    require(len(matches) == 1, f"expected one literal {label} pin")
    return matches[0]


def sdkman_pin(text):
    lines = [s for s in text.splitlines() if re.match(r"^\s*java\s*=", s)]
    require(len(lines) == 1 and re.fullmatch(rf"java={SDK}", lines[0]),
            "expected one literal java=<version>-tem in .sdkmanrc")
    candidate = lines[0].split("=")[1]
    return dict(id="tool:java", kind="tool", name="java", sdkman=True,
                major=re.match(r"\d+", candidate)[0], current=candidate,
                pinned=candidate, paths=[".sdkmanrc"])


def broker(candidate):
    # Inspect the redirect only. Never follow it to GitHub anonymously.
    conn = http.client.HTTPSConnection("broker.sdkman.io", timeout=25)
    try:
        conn.request("GET", f"/download/java/{candidate}/linuxx64")
        response = conn.getresponse()
        require(response.status in (302, 307), "missing SDKMAN download")
        return response.getheader("Location")
    except http.client.HTTPException as exc:
        raise ValueError("invalid SDKMAN broker response") from exc
    finally:
        conn.close()


def sdkman_release(major):
    candidates = [line.split("|")[-1].strip() for line in request(CATALOG).decode().splitlines()
                  if "|" in line]
    stable = {v for v in candidates if re.fullmatch(SDK, v) and re.match(r"\d+", v)[0] == major}
    require(stable, "no SDKMAN Temurin candidate for Java " + major)
    best = max(map(version, stable))
    matches = [v for v in stable if version(v) == best]
    require(len(matches) == 1, "ambiguous SDKMAN candidate")
    candidate = matches[0]
    release = tool("java", major, archive_pin=False)
    target = version(release["latest"] + "-tem")
    require(best[0] == target[0] and ("+" not in candidate or best == target)
            and broker(candidate) == release["source"], "SDKMAN does not serve the latest Temurin build")
    return dict(latest=candidate, identity=candidate, alignment=release["latest"],
                published=release["published"], source=release["source"])


def shared_bun(text):
    # Bind the two inputs to this action, not another step or job.
    step = single(rf'^      (?:- |  )uses: {re.escape(SHARED_BUN)}@{SHA} # v{SEMVER}\n'
                  r'        with:\n'
                  rf'          bun-version: "({SEMVER})"\n'
                  r'          bun-sha256: "([a-f0-9]{64})"$(?!\n(?: *\n)* {8,}\S)',
                  text, "shared Bun step")
    for field in ("bun-version", "bun-sha256"):
        single(rf"^ +{field}:", text, field)
    return step


def workflow(path, text, config):
    # Explicitly narrow grammar: unsupported step shapes must be reviewed.
    actions = {}
    for line in text.splitlines():
        if not re.match(r"^\s*(?:-\s+)?uses:", line):
            continue
        match = re.fullmatch(r"\s*(?:-\s+)?uses:\s+([\w.-]+/[\w.-]+(?:/[\w.-]+)*)@"
                             rf"(?:({SHA}) # )?v({SEMVER})", line)
        require(match, f"unsupported uses pin in {path}")
        name, sha, current = match.groups()
        repo = "/".join(name.split("/")[:2])
        require(repo in config["actions"], f"unconfigured action {repo}")
        item = dict(id="action:" + name, kind="action", name=name, repo=repo,
                    current=current, pinned=sha, paths=[path])
        owners = config.get("firstPartyActions", {})
        if repo in owners:
            require(type(owners[repo]) is int and owners[repo] > 0, "expected GitHub owner ID")
            item["ownerId"] = owners[repo]
        if repo == CI_ACTIONS:
            require(name in (SHARED_BUN, SHARED_JAVA) and sha, "expected a pinned shared setup action")
            if name == SHARED_JAVA:
                require(config.get("sdkman") is True, "shared Java requires delivery.sdkman")
            else:
                require(name not in actions, "duplicate shared Bun setup")
                step = shared_bun(text)
                yield dict(id="tool:bun", kind="tool", name="bun", current=step[1],
                           pinned="sha256:" + step[2], paths=[path], sharedBun=True)
        require(actions.setdefault(name, item) == item, f"inconsistent {name}")
    require(not (SHARED_BUN in actions and "oven-sh/setup-bun" in actions), "mixed Bun setup")
    yield from actions.values()
    for key, owner, pattern in (("bun", "oven-sh/setup-bun", SEMVER),
                                ("java", "actions/setup-java", JDK)):
        if owner not in actions:
            continue
        match = single(rf'^ +{key}-version: "({pattern})"$', text, key)
        item = dict(id="tool:" + key, kind="tool", name=key, current=match[1], paths=[path])
        if key == "bun" and "Download and verify Bun" in text:
            digest = single(r"^ +printf '%s  %s\\n' '([a-f0-9]{64})' \"\$bun_zip\""
                            r" \| sha256sum --check$", text, "Bun digest")[1]
            item["legacy"] = legacy_block(bun_archive, match[1], digest) in text
            require(item["legacy"] or bun_archive(match[1], digest) in text, "unrecognized Bun download")
            item["pinned"] = "sha256:" + digest
        if key == "java":
            major = str(config["java"])
            require(match[1].split(".")[0] == major, "unexpected Java line")
            item["major"] = major
            distro = single(r"^ +distribution: (temurin|jdkfile)$", text, "Temurin")[1]
            if distro == "jdkfile":
                digest = single(r"^ +printf '%s  %s\\n' '([a-f0-9]{64})' \"\$archive\""
                                r" \| sha256sum --check$", text, "JDK digest")[1]
                item["legacy"] = legacy_block(archive, match[1], digest) in text
                require(item["legacy"] or archive(match[1], digest) in text, "unrecognized JDK download")
                item["pinned"] = "sha256:" + digest
        yield item


def image(path, text, spec):
    name, suffix = spec["name"], spec.get("suffix", "")
    options = {}
    if "fixedTag" in spec:
        require(name == "debian" and spec["fixedTag"] == "bookworm-slim"
                and "platforms" in spec and spec.keys() <= {"name", "path", "fixedTag", "platforms"},
                "unsupported fixed image tag")
        options["fixedTag"] = spec["fixedTag"]
    if "platforms" in spec:
        targets = spec["platforms"]
        require(name != GRAAL and isinstance(targets, list) and targets
                and set(targets) <= {"linux/amd64", "linux/arm64"} and len(set(targets)) == len(targets),
                "invalid Docker Hub platforms")
        options["platforms"] = sorted(targets)
    if "versionLine" in spec:
        require(name not in (GRAAL, "ubuntu", "postgres", "oven/bun", "eclipse-temurin", "alpine/socat")
                and re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", spec["versionLine"]),
                "invalid image release line")
        options["versionLine"] = spec["versionLine"]
    if name == GRAAL:
        tag = re.fullmatch(GRAAL_TAG, spec["tag"])
        require(tag and tag[1] in (None, tag[2].split(".")[0]), "invalid GraalVM release line")
        digest = single(rf'^\s*graalImage\.set\("{re.escape(name)}@({DIGEST})"\)\s*$',
                        text, name)[1]
        return dict(id="image:" + name, kind="image", name=name, current=tag[2], tag=tag[0],
                    pinned=digest, paths=[path], agentEdit=True)
    require(re.fullmatch(r"[\w-]+(?:/[\w-]+)?", name) and re.fullmatch(r"[-.\w]*", suffix),
            "invalid image selector")
    pattern = {"postgres": r"\d+\.\d+", "ubuntu": UBUNTU,
               "eclipse-temurin": JDK.replace(r"\+", "_")}.get(name, SEMVER)
    prefix = r"(?<![\w./-])" + re.escape(name)
    label = name + suffix
    if "fixedTag" in options:
        ref = single(rf"""{prefix}[:@][^\s'"]*""", text, label)[0]
        match = re.fullmatch(rf"{name}:({re.escape(options['fixedTag'])})@({DIGEST})", ref)
        require(match, "expected a literal fixed Debian tag and digest")
        tag, digest = match.groups()
    elif spec.get("digestOnly"):
        require(name == "postgres", "unsupported digest-only format")
        tag = single(rf"// PostgreSQL ({pattern}){re.escape(suffix)};", text, label)[1]
        digest = single(rf"{prefix}@({DIGEST})\b", text, label)[1]
    else:
        tag, digest = single(rf"{prefix}:({pattern}){re.escape(suffix)}@({DIGEST})\b",
                             text, label).groups()
    if "versionLine" in options:
        require(tag.rsplit(".", 1)[0] == options["versionLine"], "installed image outside release line")
    return dict(id="image:" + label, kind="image", name=name, suffix=suffix, **options,
                current=tag.replace("_", "+"), pinned=digest, paths=[path],
                digestOnly=spec.get("digestOnly", False),
                reviewMajor=name in ("postgres", "ubuntu") or spec.get("reviewMajor", False))


def bun_manager(manifest):
    value = manifest.get("packageManager")
    if isinstance(value, str) and re.fullmatch("bun@" + TRIPLE, value):
        return value[4:]


def scan(root, config, manifests=()):
    def read(path):
        source = root / path
        require(source.resolve() == source and source.is_relative_to(root) and ".." not in source.parts,
                f"unsafe pin path {path}")
        return source.read_text()

    found = {}
    if config.get("sdkman"):
        require(config["sdkman"] is True and "java" not in config
                and "actions/setup-java" not in config.get("actions", []),
                "use .sdkmanrc as the only Java pin")
        found["tool:java"] = sdkman_pin(read(".sdkmanrc"))
    for path in config.get("workflows", []):
        for item in workflow(path, read(path), config):
            old = found.setdefault(item["id"], item)
            if old is not item:
                require(dict(old, paths=[path]) == item, "inconsistent pin across workflows")
                old["paths"].append(path)
    repos = {i["repo"] for i in found.values() if i["kind"] == "action"}
    require(repos == set(config.get("actions", [])), "missing configured action")
    owners = config.get("firstPartyActions", {})
    require(isinstance(owners, dict) and owners.keys() <= repos, "unknown first-party action")
    shared = [i for i in found.values() if i.get("repo") == CI_ACTIONS]
    require(len({(i["current"], i["pinned"]) for i in shared}) <= 1, "inconsistent shared setup release")
    for path in manifests:
        current = bun_manager(json.loads(read(path)))
        if not current:
            continue
        item = found.setdefault("tool:bun", dict(
            id="tool:bun", kind="tool", name="bun", current=current, paths=[], manifestOnly=True))
        require(item["current"] == current and path not in item["paths"],
                f"inconsistent or duplicate Bun pin at {path}")
        item.setdefault("manifests", []).append(path)
        item["paths"].append(path)
    yield from found.values()
    images = {}
    for spec in config.get("images", []):
        path = spec["path"]
        item = image(path, read(path), spec)
        old = images.setdefault(item["id"], item)
        if old is not item:
            require(path not in old["paths"] and dict(old, paths=[path]) == item,
                    "duplicate or inconsistent image across files")
            old["paths"].append(path)
    if "testcontainers" in config:
        helpers = config["testcontainers"]
        require(re.fullmatch(SEMVER, helpers["version"]) and isinstance(helpers["images"], list)
                and helpers["images"], "expected Testcontainers version and helper list")
        for ref in helpers["images"]:
            name, _, selector = ref.partition(":")
            require(re.fullmatch(r"[a-z0-9]+(?:[_-][a-z0-9]+)*(?:/[a-z0-9]+(?:[_-][a-z0-9]+)*)?", name),
                    "expected a public Docker Hub helper name")
            pattern = HELPERS.get(name, r"\d+\.\d+" if name == "postgres" else SEMVER)
            match = re.fullmatch(rf"({pattern})@({DIGEST})", selector)
            key = "image:" + name
            require(match and key not in images, "invalid or duplicate helper image")
            images[key] = dict(id=key, kind="image", name=name, suffix="", current=match[1],
                               pinned=match[2], paths=[], helper=True, agentEdit=True)
    yield from images.values()


def pages(repo, endpoint):
    # Enumerate every page. /latest can point at a maintenance branch.
    for page in range(1, 21):
        rows = json.loads(api(f"repos/{repo}/{endpoint}?per_page=100&page={page}"))
        require(isinstance(rows, list), "bad GitHub response")
        yield from rows
        if len(rows) < 100:
            return
    raise ValueError("incomplete release inventory")


def action(item):
    repo = item["repo"]
    options = [(r["tag_name"][1:], r) for r in pages(repo, "releases")
               if not r["prerelease"] and not r["draft"] and re.fullmatch("v" + SEMVER, r["tag_name"])]
    require(options, f"missing stable release for {repo}")
    latest, row = max(options, key=lambda pair: version(pair[0]))
    base = f"repos/{repo}"
    obj = json.loads(api(f"{base}/git/ref/tags/v{latest}"))["object"]
    if obj["type"] == "tag" and re.fullmatch(SHA, obj["sha"]):
        obj = json.loads(api(f"{base}/git/tags/{obj['sha']}"))["object"]
    require(obj["type"] == "commit" and re.fullmatch(SHA, obj["sha"]), "invalid action ref")
    if row.get("immutable") and re.fullmatch(SHA, row["target_commitish"]):
        require(row["target_commitish"] == obj["sha"], "release and tag disagree")
    result = dict(latest=latest, source=row["html_url"], published=utc(timestamp(row["published_at"])),
                  identity=obj["sha"], mutable=not row.get("immutable"))
    if "ownerId" in item:
        metadata = json.loads(api(base))
        require(metadata["full_name"] == repo and metadata["owner"]["id"] == item["ownerId"]
                and metadata["fork"] is False, "cannot verify first-party action ownership")
        result["verifiedOwnerId"] = item["ownerId"]
    return result


def first_party(item, config):
    owner = config.get("firstPartyActions", {}).get(item.get("repo"))
    return (item["kind"] == "action" and type(owner) is int and owner > 0
            and owner == item.get("verifiedOwnerId"))


def jdk_url(v):
    major = v.split(".")[0]
    name = f"OpenJDK{major}U-jdk_x64_linux_hotspot_{v.replace('+', '_')}.tar.gz"
    return (f"https://github.com/adoptium/temurin{major}-binaries/releases/download/"
            f"jdk-{urllib.parse.quote(v)}/{name}")


def bun_url(v):
    return f"https://github.com/oven-sh/bun/releases/download/bun-v{v}/bun-linux-x64.zip"


@functools.cache
def tool(key, major=None, archive_pin=True):
    if key == "bun":
        _, latest, dates, _ = npm("bun")
        row = json.loads(api("repos/oven-sh/bun/releases/latest"))
        require(row["tag_name"] == "bun-v" + latest and not row["prerelease"] and not row["draft"],
                "unconfirmed Bun release")
        url = bun_url(latest)
        published = max(timestamp(dates[latest]), timestamp(row["published_at"]))
    else:
        # Full release pages include every nightly build's assets (~47 MB for Java 25).
        repo = f"adoptium/temurin{major}-binaries"
        tags = [r["name"][4:] for r in pages(repo, "tags") if re.fullmatch("jdk-" + JDK, r["name"])]
        require(tags, "missing Temurin tags")
        latest = max(tags, key=version)
        row = json.loads(api(f"repos/{repo}/releases/latest"))
        require(latest.split(".")[0] == major and row["tag_name"] == "jdk-" + latest
                and not row["prerelease"] and not row["draft"], "unconfirmed Temurin release")
        url = jdk_url(latest)
        published = timestamp(row["published_at"])
    assets = [a for a in row["assets"] if a["browser_download_url"] == url and a["state"] == "uploaded"]
    require(len(assets) == 1, "missing or ambiguous tool asset")
    result = dict(latest=latest, source=url, published=utc(max(published, timestamp(assets[0]["updated_at"]))))
    if archive_pin:
        require(re.fullmatch(DIGEST, assets[0]["digest"]), "missing tool checksum")
        result["identity"] = assets[0]["digest"]
    return result


def registry_json(host, path, headers, manifest=False):
    # Do not follow redirects or send the short-lived pull token to another host.
    conn = http.client.HTTPSConnection(host, timeout=25)
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        require(response.status == 200 and not response.getheader("Link"),
                "incomplete Docker registry response")
        raw = response.read()
        data = json.loads(raw)
        require(isinstance(data, dict), "invalid Docker registry response")
        if manifest:
            digest = "sha256:" + hashlib.sha256(raw).hexdigest()
            require(data.get("schemaVersion") == 2 and response.getheader("Docker-Content-Digest") == digest,
                    "unverified image manifest")
            return digest
        return data
    except http.client.HTTPException as exc:
        raise ValueError("invalid Docker registry response") from exc
    finally:
        conn.close()


def pull_headers(repo, ghcr=False):
    host, service = ("ghcr.io", "ghcr.io") if ghcr else ("auth.docker.io", "registry.docker.io")
    auth = registry_json(host, f"/token?service={service}&scope=repository:{repo}:pull", {})
    token = auth["token"]
    require(isinstance(token, str) and re.fullmatch(r"[\w.~+/-]+=*", token, re.ASCII), "invalid Docker token")
    return {"Authorization": "Bearer " + token}


def graal(item):
    """Stay on the pinned Java and Oracle Linux lines, excluding muslib and EA variants."""
    repo = GRAAL.removeprefix("ghcr.io/")
    headers = pull_headers(repo, ghcr=True)
    prefix = f"/v2/{repo}"
    data = registry_json("ghcr.io", prefix + "/tags/list?n=1000", headers)
    require(data["name"] == repo and isinstance(data["tags"], list), "invalid GraalVM inventory")
    _, current, os_line = re.fullmatch(GRAAL_TAG, item["tag"]).groups()
    major = current.split(".")[0]
    options = [(m[2], tag) for tag in data["tags"] if (m := re.fullmatch(GRAAL_TAG, tag))
               and m[1] in (None, major) and major == m[2].split(".")[0] and m[3] == os_line]
    require(options, "missing GraalVM release")
    latest, tag = max(options, key=lambda pair: numeric(pair[0]))
    require(sum(v == latest for v, _ in options) == 1, "ambiguous GraalVM release")
    path = prefix + "/manifests/" + tag
    digest = registry_json("ghcr.io", path, dict(headers, Accept=MANIFESTS), manifest=True)
    result = dict(latest=latest, imageTag=tag, identity=digest, source="https://ghcr.io" + path)
    if digest != item["pinned"] or tag != item["tag"]:
        # OCI doesn't supply publication dates. Require the exact package version, not a build timestamp.
        endpoint = "orgs/graalvm/packages/container/native-image-community/versions?per_page=100"
        try:
            for page in range(1, 21):
                rows = json.loads(gh_client.call("api", "--hostname", "github.com", endpoint + f"&page={page}"))
                for row in rows:
                    if row["name"] == digest and tag in row["metadata"]["container"]["tags"]:
                        result["published"] = utc(timestamp(row["created_at"]))
                        return result
                if len(rows) < 100:
                    break
        except gh_client.GitHubRequestFailed:
            pass
        result["missingDate"] = True
    return result


def hub_latest(repo, name, suffix, line=None):
    # The Hub search API caps anonymous offsets at 1000. Request the entire
    # public tag list from Registry v2 and fail closed on a paginated reply.
    data = registry_json("registry-1.docker.io", f"/v2/{repo}/tags/list", pull_headers(repo))
    require(data["name"] == repo and isinstance(data["tags"], list), "unexpected Docker tag inventory")
    pattern = {"postgres": r"\d+\.\d+", "alpine/socat": HELPERS["alpine/socat"]}.get(name, SEMVER)
    versions = [match[1] for tag in data["tags"]
                if (match := re.fullmatch(f"({pattern})" + re.escape(suffix), tag))
                and (line is None or match[1].rsplit(".", 1)[0] == line)]
    require(versions, "no stable image tag")
    return max(versions, key=version)


def ubuntu_release(current):
    # Registry tags also include unreleased development images. Preserve LTS.
    lts = current.endswith(".04") and int(current[:2]) % 2 == 0
    catalogue = request("https://changelogs.ubuntu.com/meta-release").decode()
    versions = []
    for entry in re.split(r"\n\s*\n", catalogue.strip()):
        if not re.search(r"^Supported: 1$", entry, re.M):
            continue
        match = single(rf"^Version: ({UBUNTU})(?:\.\d+)?( LTS)?$", entry, "Ubuntu release")
        if not lts or match[2]:
            versions.append(match[1])
    require(versions, "no supported Ubuntu release")
    return max(versions, key=version)


def docker(item):
    if item["name"] == GRAAL:
        return graal(item)
    name, suffix = item["name"], item["suffix"]
    repo = name if "/" in name else "library/" + name
    if "fixedTag" in item:
        latest = item["fixedTag"]
    elif name == "oven/bun":
        latest = tool("bun")["latest"]
    elif name == "ubuntu":
        latest = ubuntu_release(item["current"])
    elif name == "eclipse-temurin":
        latest = tool("java", item["current"].split(".")[0], archive_pin=False)["latest"]
    else:
        latest = hub_latest(repo, name, suffix, item.get("versionLine"))
    tag = latest.replace("+", "_") + suffix
    result = dict(latest=latest, **hub_tag(repo, tag, item.get("platforms", ())))
    if "platforms" in item and latest != item["current"]:
        installed = hub_tag(repo, item["current"].replace("+", "_") + suffix, item["platforms"])
        require(installed["identity"] == item["pinned"], "installed platform index changed")
        result["installedTag"] = installed
    if item.get("helper"):
        result["installedTag"] = (dict(result) if latest == item["current"]
                                  else hub_tag(repo, item["current"]))
    return result


def hub_tag(repo, tag, platforms=()):
    url = f"{HUB}/{repo}/tags/{tag}"
    row = json.loads(request(url))
    require(isinstance(row, dict) and row.get("name") == tag, "unexpected Docker Hub tag")
    if not platforms and not row.get("digest"):
        # Older Docker Hub entries expose only per-platform digests.
        row["digest"] = registry_json("registry-1.docker.io", f"/v2/{repo}/manifests/{tag}",
                                      dict(pull_headers(repo), Accept=MANIFESTS), manifest=True)
    require(re.fullmatch(DIGEST, row["digest"]), f"invalid digest {tag}")
    pushed = timestamp(row["tag_last_pushed"])
    result = dict(identity=row["digest"], source=url)
    for target in platforms:
        os_name, arch = target.split("/")
        require(isinstance(row["images"], list) and all(isinstance(i, dict) for i in row["images"]),
                "missing platform inventory")
        matches = [i for i in row["images"] if i.get("os") == os_name and i.get("architecture") == arch]
        require(len(matches) == 1, "missing or ambiguous platform " + target)
        image = matches[0]
        variants = (None, "", "v8") if arch == "arm64" else (None, "")
        require(image.get("variant") in variants and image.get("status", "active") == "active"
                and re.fullmatch(DIGEST, image["digest"]), "unsupported platform image")
        date = timestamp(image["last_pushed"])
        pushed = max(pushed, date)
        result.setdefault("platformEvidence", {})[target] = dict(digest=image["digest"], published=utc(date))
    return dict(result, published=utc(pushed))


def discover(item):
    if item.get("sdkman"):
        return sdkman_release(item["major"])
    if item["kind"] == "action":
        return action(item)
    if item["kind"] == "image":
        return docker(item)
    return tool(item["name"], item.get("major"))


def archive(v, checksum):
    return f"""      - name: Download and verify Temurin JDK
        env:
          GH_TOKEN: ${{{{ github.token }}}}
        run: |
          archive="$RUNNER_TEMP/temurin-jdk.tar.gz"
          gh release download 'jdk-{v}' --repo 'github.com/adoptium/temurin{v.split('.')[0]}-binaries' \\
            --pattern '{jdk_url(v).split('/')[-1]}' --output "$archive"
          printf '%s  %s\\n' '{checksum}' "$archive" | sha256sum --check
"""


def bun_archive(v, checksum):
    return f"""      - name: Download and verify Bun
        env:
          GH_TOKEN: ${{{{ github.token }}}}
        run: |
          bun_zip="$RUNNER_TEMP/bun-linux-x64.zip"
          gh release download 'bun-v{v}' --repo github.com/oven-sh/bun \\
            --pattern 'bun-linux-x64.zip' --output "$bun_zip"
          printf '%s  %s\\n' '{checksum}' "$bun_zip" | sha256sum --check
          unzip -q "$bun_zip" -d "$RUNNER_TEMP"
          install -Dm755 "$RUNNER_TEMP/bun-linux-x64/bun" "$HOME/.bun/bin/bun"
"""


def legacy_block(download, v, checksum):
    """Recognize the old literal step solely to replace it with authenticated gh."""
    url, var = (jdk_url(v), "archive") if download == archive else (bun_url(v), "bun_zip")
    block = download(v, checksum).splitlines(keepends=True)
    return (block[0] + "".join(block[3:5])
            + f'          curl --fail --silent --show-error --location --output "${var}" \\\n'
            + f"            '{url}'\n" + "".join(block[7:]))


def change(text, item):
    name, old, new = item["name"], item["current"], item["latest"]
    pin, target = item.get("pinned"), item["identity"]

    def replace(before, after):
        nonlocal text
        require(text.count(before) == 1, f"stale pin: {name}")
        text = text.replace(before, after)

    if item.get("sdkman"):
        require(sdkman_pin(text)["current"] == old, "stale SDKMAN pin")
        text = re.sub(rf"^java={re.escape(old)}$", "java=" + new, text, flags=re.M)
    elif item["kind"] == "action":
        before = (pin + " # " if pin else "") + "v" + old
        text, count = re.subn(rf"^( *(?:- +)?uses: +){re.escape(name+'@'+before)}$",
                              rf"\g<1>{name}@{target} # v{new}", text, flags=re.M)
        require(count, "stale action pin")
    elif item.get("sharedBun"):
        step = shared_bun(text)
        require((step[1], "sha256:" + step[2]) == (old, pin), "stale shared Bun inputs")
        require(re.fullmatch(DIGEST, target) and re.fullmatch(SEMVER, new), "invalid Bun release")
        text = text[:step.start(1)] + new + text[step.end(1):step.start(2)] + target[7:] + text[step.end(2):]
    elif item["kind"] == "image":
        suffix = item["suffix"]
        if "fixedTag" in item:
            require(old == new == item["fixedTag"] and re.fullmatch(DIGEST, target),
                    "expected a digest-only refresh of the fixed image tag")
        if item["digestOnly"]:
            replace(f"// PostgreSQL {old}{suffix};", f"// PostgreSQL {new}{suffix};")
            replace(name + "@" + pin, name + "@" + target)
        else:
            replace(f"{name}:{old.replace('+', '_')}{suffix}@{pin}",
                    f"{name}:{new.replace('+', '_')}{suffix}@{target}")
    else:
        replace(f'{name}-version: "{old}"', f'{name}-version: "{new}"')
        download = archive if name == "java" else bun_archive
        block = download(new, target.split(":")[1])
        if pin:
            digest = pin.split(":")[1]
            replace(legacy_block(download, old, digest) if item.get("legacy") else download(old, digest), block)
        else:
            owner = "actions/setup-java" if name == "java" else "oven-sh/setup-bun"
            marker = "      - uses: " + owner + "@"
            replace(marker, block + marker)
            if name == "java":
                replace("          distribution: temurin\n", "          distribution: jdkfile\n"
                        "          jdkFile: ${{ runner.temp }}/temurin-jdk.tar.gz\n")
    return text


def change_manager(text, item):
    data = json.loads(text)
    require(bun_manager(data) == item["current"], "stale Bun packageManager")
    require(re.fullmatch(TRIPLE, item["latest"]) and re.fullmatch(DIGEST, item["identity"]),
            "invalid Bun release")
    match = single(r'"packageManager"\s*:\s*"bun@(' + re.escape(item["current"]) + ')"',
                   text, "Bun packageManager")
    result = text[:match.start(1)] + item["latest"] + text[match.end(1):]
    data["packageManager"] = "bun@" + item["latest"]
    require(json.loads(result) == data, "ambiguous Bun packageManager edit")
    return result


def apply(root, items, config, cutoff):
    files = set()
    for item in items:
        require(not item.get("agentEdit") and item["status"] == "ready" and (timestamp(item["published"]) <= cutoff
                or first_party(item, config)),
                "unverified delivery pin")
        for path in item["paths"]:
            file = root / path
            edit = change_manager if path in item.get("manifests", ()) else change
            file.write_text(edit(file.read_text(), item))
            files.add(path)
    manifests = [path for item in items for path in item.get("manifests", ())]
    actual = {row["id"]: row for row in scan(root, config, manifests)}
    for item in items:
        row = actual[item["id"]]
        require(row.get("manifests") == item.get("manifests"), "Bun packageManager did not round-trip")
        require(row["current"] == item["latest"] and row.get("pinned", item["identity"]) == item["identity"],
                "delivery pin did not round-trip")
    return files
