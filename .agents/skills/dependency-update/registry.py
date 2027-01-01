"""Public registry evidence. A failed lookup never selects an older version."""
import datetime as dt
import email.utils
import functools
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
SECONDS = 259200


class RegistryRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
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
    date = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    require(date.tzinfo, "missing UTC offset")
    return date.timestamp()


def parallel(fn, items):
    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(fn, items))


def request(url, head=False):
    req = urllib.request.Request(url, method="HEAD" if head else "GET",
                                 headers={"User-Agent": "dependency-update/1"})
    require(req.host in {"registry.npmjs.org", "plugins.gradle.org", "repo.maven.apache.org",
                         "services.gradle.org", "hub.docker.com", "api.sdkman.io",
                         "changelogs.ubuntu.com"}, "unsupported registry")
    for attempt in range(3):
        try:
            with HTTP.open(req, timeout=25) as response:
                require(response.url.startswith("https://"), "insecure redirect")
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


@functools.lru_cache(maxsize=None)
def artifact_date(coord, version, filename=None, portal=False):
    artifact = coord.split(":")[1]
    filename = filename or f"{artifact}-{version}.pom"
    for part in (filename, version):
        require(re.fullmatch(r"[\w][\w.+-]*", part), f"invalid Maven path {part}")
    path = f"{maven_path(coord)}/{version}/{filename}"
    for repo in ([PORTAL] if portal else [CENTRAL, PORTAL]):
        url = f"{repo}/{path}"
        try:
            headers = request(url, head=True)
        except urllib.error.HTTPError as exc:
            if repo == CENTRAL and exc.code == 404:
                continue
            raise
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


def discover(item):
    kind, name = item["kind"], item["name"]
    if kind == "wrapper":
        return gradle_release()
    if kind == "bun":
        url, latest, dates, _ = npm(name)
        require(latest, f"no stable release {name}")
        return dict(latest=latest, source=url, published=utc(timestamp(dates[latest])))
    portal = kind == "plugin"
    url = f"{PORTAL if portal else CENTRAL}/{maven_path(name)}/maven-metadata.xml"
    metadata = ET.fromstring(request(url))
    versions = [e.text for e in metadata.findall("versioning/versions/version")]
    stable = [v for v in versions if re.fullmatch(r"\d+(?:\.\d+){1,3}", v)]
    require(stable, f"unsupported Maven release scheme {name}")
    latest = max(stable, key=numeric)
    # Don't treat an unrecognised newer stable scheme as a prerelease.
    for v in versions:
        prefix = re.match(r"\d+(?:\.\d+)*", v)
        if prefix and numeric(prefix[0]) > numeric(latest) and not re.search(
                r"(?i)[.-](?:rc|m|alpha|beta|eap|snapshot|dev|preview|milestone)(?:\d|[.-]|$)", v):
            raise ValueError(f"ambiguous Maven release {v}")
    return dict(latest=latest, **artifact_date(name, latest, portal=portal))


def decide(item, cutoff, policy, observations=None):
    import pins

    try:
        delivery = item["kind"] in pins.KINDS
        item.update(pins.discover(item) if delivery else discover(item))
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
        if pins.version(v) < pins.version(current):
            raise ValueError("latest release behind installed pin")
        if (v == current and item.get("pinned") and item["pinned"] != item["identity"]
                and item["kind"] != "image"):
            raise ValueError("published identity changed for pinned version")
        if item.get("missingDate"):
            raise ValueError("cannot date the new GHCR digest; check read:packages access")
        if item.get("helper") and v != current and (
                item["installedTag"]["identity"] != item["pinned"]
                or timestamp(item["installedTag"]["published"]) > cutoff):
            status = "audit"
            item["reason"] = "installed helper tag changed or is still cooling"
        elif v == current and not item.get("legacy") and (not delivery or item.get("pinned") == item["identity"]):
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
