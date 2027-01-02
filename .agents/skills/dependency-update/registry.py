"""Public registry evidence. A failed lookup never selects an older version."""
import datetime as dt
import email.utils
import functools
import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import gh_client

CENTRAL = "https://repo.maven.apache.org/maven2"
PORTAL = "https://plugins.gradle.org/m2"
GOOGLE = "https://dl.google.com/dl/android/maven2"
SDK = "https://dl.google.com/android/repository"
SECONDS = 259200


class RegistryRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require(req.host != "pypi.org", "unexpected PyPI redirect")
        require(req.host != "dl.google.com", "unexpected Google repository redirect")
        dest = urllib.parse.urlsplit(newurl)
        host = (dest.hostname or "").rstrip(".")
        require(dest.scheme == "https" and not any(
            host == domain or host.endswith("." + domain)
            for domain in ("github.com", "githubusercontent.com", "githubassets.com")),
            "unsupported registry redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


HTTP = urllib.request.build_opener(RegistryRedirect)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def utc(stamp):
    return dt.datetime.fromtimestamp(stamp, dt.timezone.utc).isoformat()


def timestamp(text):
    require(isinstance(text, str), "missing publication date")
    date = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    require(date.tzinfo, "missing UTC offset")
    return date.timestamp()


def parallel(fn, items):
    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(fn, items))


def request(url, head=False, digest=None):
    req = urllib.request.Request(url, method="HEAD" if head else "GET",
                                 headers={"User-Agent": "dependency-update/1"})
    require(req.host in {"registry.npmjs.org", "plugins.gradle.org", "repo.maven.apache.org",
                         "services.gradle.org", "hub.docker.com", "api.sdkman.io",
                         "changelogs.ubuntu.com", "dl.google.com", "pypi.org"}, "unsupported registry")
    for attempt in range(3):
        try:
            with HTTP.open(req, timeout=25) as response:
                require(response.url.startswith("https://"), "insecure redirect")
                if digest is not None:
                    require(not head and hashlib.file_digest(response, "sha256").hexdigest() == digest,
                            f"resolved SHA-256 differs from repository: {url}")
                    return response.headers
                return response.headers if head else response.read()
        except (OSError, http.client.IncompleteRead) as exc:
            if attempt == 2 or getattr(exc, "code", 500) not in (429, 500, 502, 503, 504):
                raise
            time.sleep(2 ** attempt)


def numeric(value):
    return tuple(int(i) for i in value.split("."))


@functools.lru_cache(maxsize=256)
def npm(name):
    require(re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+", name), f"invalid npm name {name}")
    url = "https://registry.npmjs.org/" + urllib.parse.quote(name, safe="@")
    data = json.loads(request(url))
    versions = data["versions"]
    stable = [v for v in versions if re.fullmatch(r"\d+\.\d+\.\d+", v)]
    latest = max(stable, key=numeric) if stable else None
    return url, latest, data["time"], {
        v: info.get("dist", {}).get("integrity") for v, info in versions.items()
    }


def npm_evidence(name, version, integrity):
    url, _, dates, hashes = npm(name)
    require(integrity and hashes.get(version) == integrity, f"integrity mismatch {name}@{version}")
    return {"package": f"{name}@{version}", "published": utc(timestamp(dates[version])), "source": url}


def maven_path(coord):
    require(re.fullmatch(r"[\w.-]+:[\w.-]+", coord), f"invalid Maven name {coord}")
    group, artifact = coord.split(":")
    return f"{group.replace('.', '/')}/{artifact}"


def maven_request(path, repos, head=False):
    for repo in repos:
        url = f"{repo}/{path}"
        try:
            return repo, request(url, head=head)
        except urllib.error.HTTPError as exc:
            if exc.code != 404 or repo == repos[-1]:
                raise


def repositories(plugin, google, artifact=False):
    if google:
        return (GOOGLE, CENTRAL, PORTAL) if plugin else (GOOGLE, CENTRAL)
    if plugin:
        return (PORTAL,)
    return (CENTRAL, PORTAL) if artifact else (CENTRAL,)


def variant_path(repo, coord, version, filename, module_digest, digest):
    """Resolve Gradle's logical file only through its verified component metadata."""
    group, artifact = coord.split(":")
    base = f"{maven_path(coord)}/{version}"
    raw = request(f"{repo}/{base}/{artifact}-{version}.module")
    require(hashlib.sha256(raw).hexdigest() == module_digest, "unverified Gradle module metadata")
    metadata = json.loads(raw)
    component = metadata["component"]
    parent = re.sub(r"-(?:android|jvm)$", "", artifact)
    require(component["group"] == group and component["version"] == version and (
            component["module"] == artifact or (
                component["module"] == parent and component.get("url") ==
                f"../../{parent}/{version}/{parent}-{version}.module")), "wrong metadata component")
    urls = set()
    for variant in metadata["variants"]:
        for file in variant.get("files", []):
            if file["name"] == filename:
                require(file.get("sha256", digest) == digest, "different Gradle variant checksum")
                urls.add(file["url"])
    if not urls:
        return f"{base}/{filename}"
    require(len(urls) == 1, "ambiguous Gradle variant")
    relative, = urls
    if re.fullmatch(r"[\w][\w.+-]*", relative):
        return f"{base}/{relative}"
    android = version.removesuffix("-jre") + "-android"
    require(coord == "com.google.guava:guava" and version.endswith("-jre")
            and filename == f"guava-{android}.jar" and relative == f"../{android}/{filename}",
            "unsupported Gradle variant path")
    return f"{maven_path(coord)}/{android}/{filename}"


@functools.lru_cache(maxsize=None)
def artifact_date(coord, version, filename=None, portal=False, google=False, origin=None, digest=None,
                  module_digest=None):
    artifact = coord.split(":")[1]
    filename = filename or f"{artifact}-{version}.pom"
    for part in (filename, version):
        require(re.fullmatch(r"[\w][\w.+-]*", part), f"invalid Maven path {part}")
    path = f"{maven_path(coord)}/{version}/{filename}"
    repos = repositories(portal, google, artifact=True)
    if origin:
        require(origin in repos, "unexpected Maven origin")
        repos = (origin,)
    if google and digest is not None:
        # Gradle sticks with the component's repository. Never look up a
        # missing JAR independently in a later repository.
        pom = f"{maven_path(coord)}/{version}/{artifact}-{version}.pom"
        repo, _ = maven_request(pom, repos, head=True)
        if module_digest and not filename.endswith((".pom", ".module")):
            path = variant_path(repo, coord, version, filename, module_digest, digest)
        headers = request(f"{repo}/{path}", digest=digest)
    else:
        repo, headers = maven_request(path, repos, head=True)
    url = f"{repo}/{path}"
    require(headers.get("Last-Modified"), f"missing publication evidence: {url}")
    date = email.utils.parsedate_to_datetime(headers["Last-Modified"])
    require(date.tzinfo, f"missing publication evidence: {url}")
    return {"package": f"{coord}:{version}", "published": utc(date.timestamp()), "source": url}


def gradle_release():
    url = "https://api.github.com/repos/gradle/gradle/releases/latest"
    release = json.loads(gh_client.api("repos/gradle/gradle/releases/latest"))
    current = json.loads(request("https://services.gradle.org/versions/current"))
    v = current["version"]
    require(re.fullmatch(r"\d+\.\d+\.\d+", v) and release["tag_name"] == "v" + v
            and not release["prerelease"] and not current["snapshot"], "ambiguous Gradle release")
    for k in ("checksum", "wrapperChecksum"):
        require(re.fullmatch("[a-f0-9]{64}", current[k]), "missing Gradle checksum")
    return dict(latest=v, source=url, published=utc(timestamp(release["published_at"])),
                checksum=current["checksum"], wrapperChecksum=current["wrapperChecksum"])


MAVEN_NUMBER = r"\d+(?:\.\d+){1,3}"


def androidx_preview(name, value):
    return name.startswith("androidx.") and re.fullmatch(r"\d+\.\d+\.\d+-(?:alpha|beta|rc)\d{2}", value)


def maven_scheme(name, current):
    if name == "org.json:json" and re.fullmatch(r"[0-9]{8}", current):
        dt.datetime.strptime(current, "%Y%m%d")
        return r"[0-9]{8}"
    if name == "com.google.guava:guava" and current.endswith("-android"):
        return MAVEN_NUMBER + "-android"
    return MAVEN_NUMBER


def maven_key(value):
    return numeric(value.partition("-")[0])


def android_build_tools(major=None):
    import android_sdk
    root = ET.fromstring(request(f"{SDK}/repository2-3.xml"))
    releases = {}
    for package in root.findall("remotePackage"):
        match = re.fullmatch(r"build-tools;(\d+\.\d+\.\d+)", package.get("path", ""))
        if (not match or package.get("obsolete") == "true" or package.find("revision/preview") is not None
                or package.find('channelRef[@ref="channel-0"]') is None):
            continue
        if major is not None and match[1].split(".")[0] != major:
            continue
        require(match[1] not in releases, "duplicate Build Tools release")
        releases[match[1]] = package
    latest = max(releases, key=numeric)
    revision = releases[latest].find("revision")
    require(revision is not None and tuple(int(revision.findtext(key, "0"))
            for key in ("major", "minor", "micro")) == numeric(latest), "incorrect Build Tools revision")
    archives = releases[latest].findall('archives/archive[host-os="linux"]/complete')
    require(len(archives) == 1, "expected one Linux Build Tools archive")
    archive = archives[0]
    filename = archive.findtext("url", "")
    name = re.fullmatch(r"build-tools_r(\d+(?:\.\d+){0,2})[-_]linux\.zip", filename)
    require(name and (numeric(name[1]) + (0, 0))[:3] == numeric(latest), "unexpected Build Tools path")
    return android_sdk.payload(archive, filename, latest, 256 * 1024**2)


def discover(item, google=False):
    kind, name = item["kind"], item["name"]
    if kind == "pypi":
        import pypi
        return pypi.discover(item)
    if kind == "sdk":
        if "archive" in item:
            import android_sdk
            return android_sdk.discover(item)
        require(google and name == "android-build-tools", "unsupported Android SDK configuration")
        return android_build_tools()
    if kind == "wrapper":
        return gradle_release()
    if kind == "bun":
        if name == "electron":
            require(item.get("electronTargets"), "missing Electron runtime targets")
        url, latest, dates, _ = npm(name)
        require(latest, f"no stable release {name}")
        return dict(latest=latest, source=url, published=utc(timestamp(dates[latest])))
    portal = kind == "plugin"
    origin, body = maven_request(f"{maven_path(name)}/maven-metadata.xml", repositories(portal, google))
    metadata = ET.fromstring(body)
    versions = [e.text for e in metadata.findall("versioning/versions/version")]
    current = item["current"]
    scheme = maven_scheme(name, current)
    stable = [v for v in versions if re.fullmatch(scheme, v)]
    if androidx_preview(name, current):
        require(current in versions, "installed AndroidX preview absent from metadata")
        stable = [v for v in stable if maven_key(v) >= maven_key(current)]
    else:
        require(stable, f"unsupported Maven release scheme {name}")
    latest = max(stable, key=maven_key, default=current)
    if name == "org.json:json" and scheme != MAVEN_NUMBER:
        dt.datetime.strptime(latest, "%Y%m%d")
    # Don't treat an unrecognised newer stable scheme as a prerelease.
    for v in versions:
        if scheme.endswith("-android") and re.fullmatch(MAVEN_NUMBER + "-jre", v):
            continue
        prefix = re.match(r"\d+(?:\.\d+)*", v)
        if prefix and numeric(prefix[0]) > maven_key(latest) and not re.search(
                r"(?i)[.-](?:rc|m|alpha|beta|eap|snapshot|dev|preview|milestone)(?:\d|[.-]|$)", v):
            raise ValueError(f"ambiguous Maven release {v}")
    return dict(latest=latest, **artifact_date(name, latest, portal=portal, google=google, origin=origin))


def decide(item, cutoff, policy, observations=None):
    import pins

    try:
        delivery = item["kind"] in pins.KINDS
        google = policy.get("gradle", {}).get("googleMaven") is True
        item.update(pins.discover(item) if delivery else discover(item, google))
        v = item["latest"]
        current = item["current"]
        owned = pins.first_party(item, policy.get("delivery", {}))
        if item.get("mutable") and not owned:
            # Publication alone cannot date the commit behind a movable tag.
            record = (observations or {}).get(item["id"], {})
            if (record.get("version"), record.get("sha")) != (v, item["identity"]):
                record = dict(version=v, sha=item["identity"], since=utc(time.time()))
            if observations is not None:
                observations[item["id"]] = record
            item["observed"] = record["since"]
        version = maven_key if item["kind"] == "maven" else pins.version
        if "fixedTag" in item:
            require(item["kind"] == "image" and v == current == item["fixedTag"], "fixed image tag changed")
        elif version(v) < version(current):
            raise ValueError("latest release behind installed pin")
        if (v == current and item.get("pinned") and item["pinned"] != item["identity"]
                and item["kind"] != "image"):
            raise ValueError("published identity changed for pinned version")
        if item.get("missingDate"):
            raise ValueError("cannot date the new GHCR digest; check read:packages access")
        if item.get("lockedPublished") and timestamp(item["lockedPublished"]) > cutoff:
            status = "audit"
            item["reason"] = "installed Python wheel is still cooling"
        elif (item["kind"] == "image" and item.get("platforms")
              and item.get("installedTag", item)["identity"] == item["pinned"]
              and timestamp(item.get("installedTag", item)["published"]) > cutoff):
            status = "audit"
            item["reason"] = "installed image index or platform is still cooling"
        elif item["kind"] == "maven" and androidx_preview(item["name"], v):
            status = "audit"
            item["reason"] = "installed AndroidX prerelease has no qualifying stable successor"
        elif item.get("helper") and v != current and (
                item["installedTag"]["identity"] != item["pinned"]
                or timestamp(item["installedTag"]["published"]) > cutoff):
            status = "audit"
            item["reason"] = "installed helper tag changed or is still cooling"
        elif v == current and not item.get("legacy") and (
                not delivery or item.get("manifestOnly") or item.get("pinned") == item["identity"]):
            status = "current"
        elif item["id"] in policy.get("manual", {}):
            status = "audit"
            item["reason"] = policy["manual"][item["id"]]
        elif item.get("reviewMajor") and v.split(".")[0] != current.split(".")[0]:
            status = "audit"
            item["reason"] = "major migration requires review"
        elif owned:
            require(timestamp(item["published"]) <= time.time(), "future release timestamp")
            status = "ready"
        elif timestamp(item["published"]) > cutoff or (
                "observed" in item and timestamp(item["observed"]) > cutoff):
            status = "cooling"
        else:
            status = "ready"
    except (OSError, http.client.IncompleteRead, ValueError, TypeError, KeyError, ET.ParseError) as exc:
        status = "unknown"
        item["reason"] = str(exc)[:240]
    item["status"] = status
    return item


def starvation(previous, items, limit):
    history = dict(previous)
    for item in items:
        key = item["id"]
        if item["status"] == "cooling":
            record = history.setdefault(key, {"count": 0})
            identity = item.get("identity", item["latest"])
            if record.get("version") != identity:
                record.update(version=identity, count=record["count"] + 1)
            if record["count"] >= limit:
                item["status"] = "audit"
                item["reason"] = f"{record['count']} distinct cooling releases observed"
        elif item["status"] in ("current", "ready"):
            history.pop(key, None)
    return history
