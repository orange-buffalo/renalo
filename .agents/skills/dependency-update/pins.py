"""Literal GitHub Actions, Linux x64 tools and Docker Hub digest pins."""
import functools
import http.client
import json
import re
import urllib.parse

from gh_client import api
from registry import npm, numeric, request, require, timestamp, utc

KINDS = {"action", "tool", "image"}
HUB = "https://hub.docker.com/v2/repositories"
SEMVER = r"\d+\.\d+\.\d+"
JDK = r"\d+\.\d+\.\d+(?:\.\d+)?\+\d+"
SDK = r"\d+(?:\.\d+){0,3}(?:\+\d+)?-tem"
CATALOG = "https://api.sdkman.io/2/candidates/java/linuxx64/versions/list?current=&installed="
SHA = r"[0-9a-f]{40}"
DIGEST = r"sha256:[0-9a-f]{64}"


def version(text):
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
        require(actions.setdefault(name, item) == item, f"inconsistent {name}")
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
    require(re.fullmatch(r"[\w-]+(?:/[\w-]+)?", name) and re.fullmatch(r"[-.\w]*", suffix),
            "invalid image selector")
    pattern = {"postgres": r"\d+\.\d+", "eclipse-temurin": JDK.replace(r"\+", "_")}.get(name, SEMVER)
    prefix = r"(?<![\w./-])" + re.escape(name)
    label = name + suffix
    if spec.get("digestOnly"):
        require(name == "postgres", "unsupported digest-only format")
        tag = single(rf"// PostgreSQL ({pattern}){re.escape(suffix)};", text, label)[1]
        digest = single(rf"{prefix}@({DIGEST})\b", text, label)[1]
    else:
        tag, digest = single(rf"{prefix}:({pattern}){re.escape(suffix)}@({DIGEST})\b",
                             text, label).groups()
    return dict(id="image:" + label, kind="image", name=name, suffix=suffix,
                current=tag.replace("_", "+"), pinned=digest, paths=[path],
                digestOnly=spec.get("digestOnly", False), reviewMajor=spec.get("reviewMajor", False))


def scan(root, config):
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
    yield from found.values()
    for spec in config.get("images", []):
        yield image(spec["path"], read(spec["path"]), spec)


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
    return dict(latest=latest, source=row["html_url"], published=utc(timestamp(row["published_at"])),
                identity=obj["sha"], mutable=not row.get("immutable"))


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


def hub_latest(base, name, suffix):
    # Only full numeric tags for the specified variant; never use a moving alias.
    pattern = r"\d+\.\d+" if name == "postgres" else SEMVER
    versions = []
    for page in range(1, 31):
        url = f"{base}?name={urllib.parse.quote(suffix)}&page_size=100&page={page}"
        data = json.loads(request(url))
        for row in data["results"]:
            if match := re.fullmatch(f"({pattern})" + re.escape(suffix), row["name"]):
                versions.append(match[1])
        if not data["next"]:
            require(versions, "no stable image tag")
            return max(versions, key=numeric)
    raise ValueError("incomplete Docker tag inventory")


def docker(item):
    name, suffix = item["name"], item["suffix"]
    repo = name if "/" in name else "library/" + name
    base = f"{HUB}/{repo}/tags"
    if name == "oven/bun":
        latest = tool("bun")["latest"]
    elif name == "eclipse-temurin":
        latest = tool("java", item["current"].split(".")[0], archive_pin=False)["latest"]
    else:
        latest = hub_latest(base, name, suffix)
    tag = latest.replace("+", "_") + suffix
    url = base + "/" + tag
    row = json.loads(request(url))
    require(row["name"] == tag and re.fullmatch(DIGEST, row["digest"]), f"invalid digest {tag}")
    return dict(latest=latest, identity=row["digest"], source=url,
                published=utc(timestamp(row["tag_last_pushed"])))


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
    elif item["kind"] == "image":
        suffix = item["suffix"]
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


def apply(root, items, config, cutoff):
    files = set()
    for item in items:
        require(item["status"] == "ready" and timestamp(item["published"]) <= cutoff,
                "unverified delivery pin")
        for path in item["paths"]:
            file = root / path
            file.write_text(change(file.read_text(), item))
            files.add(path)
    actual = {row["id"]: row for row in scan(root, config)}
    for item in items:
        row = actual[item["id"]]
        require(row["current"] == item["latest"] and row.get("pinned", item["identity"]) == item["identity"],
                "delivery pin did not round-trip")
    return files
