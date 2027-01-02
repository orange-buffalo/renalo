"""Inventory public pip inputs and check wheel evidence without executing pip."""
import json
import operator
from pathlib import Path
import re

import registry
from registry import numeric, require, timestamp, utc

ARCH = {"linux/amd64": "x86_64", "linux/arm64": "aarch64"}
NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
VERSION = r"[0-9]+(?:\.[0-9]+)*"
PIN = re.compile(rf"({NAME})(?:\[({NAME}(?:,{NAME})*)\])?==({VERSION})")
COMPARE = {"<": operator.lt, "<=": operator.le, ">": operator.gt,
           ">=": operator.ge, "==": operator.eq, "!=": operator.ne}


def normalize(name):
    require(re.fullmatch(NAME, name), "invalid distribution name")
    return re.sub(r"[-_.]+", "-", name).lower()


def paths(config):
    require(config.keys() == {"version", "inputs", "platforms", "glibc"}
            and re.fullmatch(r"3\.\d+", config["version"]) and re.fullmatch(r"2\.\d+", config["glibc"]),
            "expected Python and glibc minor versions")
    targets = config["platforms"]
    require(isinstance(targets, list) and targets and set(targets) <= ARCH.keys()
            and len(set(targets)) == len(targets), "invalid Python platforms")
    files = {}
    for path in config["inputs"]:
        require(re.fullmatch(r"(?:[\w.-]+/)*[\w.-]+\.in", path)
                and not {".", ".."}.intersection(path.split("/")) and path not in files,
                "invalid requirements path")
        files[path] = str(Path(path).with_suffix(".lock"))
    require(files, "missing Python inputs")
    return files


def lines(root, path):
    file = root / path
    require(file.resolve() == file and file.is_file(), "missing or linked Python input")
    pending = []
    for raw in file.read_text().splitlines():
        value = raw.strip()
        if not value or value.startswith("#"):
            require(not pending, "interrupted requirement continuation")
            continue
        part = value.removesuffix("\\").strip()
        require(part and "\\" not in part, "invalid requirement continuation")
        pending.append(part)
        if not value.endswith("\\"):
            yield " ".join(pending)
            pending = []
    require(not pending, "unfinished requirement continuation")


def scan(root, config):
    """Each -r references an earlier input. Included locks must agree in full."""
    locks, found = {}, {}
    for path, target in paths(config).items():
        direct, included = {}, set()
        for line in lines(root, path):
            include = re.fullmatch(r"-r\s+([\w.-]+\.in)", line)
            if include:
                child = str(Path(path).with_name(include[1]))
                require(child in locks, "unreviewed or unordered include")
                included.update(locks[child])
                continue
            match = PIN.fullmatch(line)
            require(match, "expected an exact public Python pin")
            name = normalize(match[1])
            require(name not in direct, "duplicate Python input")
            direct[name] = match[3], match[2]
        require(direct or included, "empty Python input")
        locked = locks[path] = set()
        for line in lines(root, target):
            pin, *options = line.split()
            match = PIN.fullmatch(pin)
            require(match and not match[2] and options and all(
                re.fullmatch("--hash=sha256:[0-9a-f]{64}", opt) for opt in options), "expected locked wheels")
            name = normalize(match[1])
            hashes = sorted(opt.split(":")[1] for opt in options)
            require(name not in locked and len(hashes) == len(set(hashes)), "duplicate lock entry")
            locked.add(name)
            row = found.setdefault(name, dict(
                id="pypi:" + name, kind="pypi", name=name, current=match[3], hashes=hashes,
                paths=[], direct=False, extras={}, agentEdit=True, python=config["version"],
                platforms=config["platforms"], glibc=config["glibc"]))
            require((row["current"], row["hashes"]) == (match[3], hashes), "inconsistent Python locks")
            row["paths"].append(target)
            if name in direct:
                require(direct[name][0] == match[3], "manifest/lock mismatch")
                row["direct"] = True
                row["paths"].append(path)
                row["extras"][path] = direct[name][1]
        require(included | direct.keys() <= locked, "missing Python lock entries")
    return list(found.values())


def supports(spec, python):
    """Only accept constraints valid for the whole configured CPython minor."""
    if spec is None or spec == "":
        return True
    require(isinstance(spec, str), "invalid Requires-Python")
    target = numeric(python)
    for clause in spec.split(","):
        match = re.fullmatch(r"\s*(>=|<=|==|!=|>|<)\s*(\d+(?:\.\d+){0,2})(\.\*)?\s*", clause)
        require(match, "unsupported Requires-Python")
        op, parts = match[1], numeric(match[2])
        if match[3]:
            require(op in ("==", "!=") and len(parts) <= 2, "unsupported Python wildcard")
            valid = COMPARE[op](target[:len(parts)], parts)
        else:
            bound = (parts + (0, 0))[:3]
            if target == bound[:2]:
                valid = op == ">=" and bound[2] == 0
            else:
                valid = COMPARE[op](target, bound[:2])
        if not valid:
            return False
    return True


def targets(item, release, filename):
    require(filename.endswith(".whl"), "invalid wheel filename")
    parts = filename[:-4].split("-")
    require(len(parts) in (5, 6) and normalize(parts[0]) == item["name"]
            and parts[1] == release, "wheel identity mismatch")
    interpreters, abi, tags = parts[-3:]
    minor = numeric(item["python"])[1]
    cp = f"cp3{minor}"
    compatible = False
    for interp in interpreters.split("."):
        stable = re.fullmatch(r"cp3(\d+)", interp)
        compatible |= ((interp in ("py3", "py3" + str(minor), cp) and abi == "none")
                       or (interp == cp and abi == cp)
                       or (stable is not None and 2 <= int(stable[1]) <= minor and abi == "abi3"))
    if not compatible:
        return set()
    if tags == "any" and abi == "none":
        return set(item["platforms"])
    covered = set()
    for tag in tags.split("."):
        match = re.fullmatch(r"manylinux(1|2010|2014|_2_\d+)_(x86_64|aarch64)", tag)
        if match:
            floor = {"1": 5, "2010": 12, "2014": 17}.get(match[1], int(match[1].split("_")[-1]))
            if floor <= numeric(item["glibc"])[1]:
                covered.update(p for p in item["platforms"] if ARCH[p] == match[2])
    return covered


def wheels(item, release, files, locked=False):
    # The lock records every non-yanked wheel, including other operating systems.
    # Verify all recorded hashes; only compatible wheels count toward platform coverage.
    hashes, covered, dates = set(), set(), []
    for row in files:
        if row["packagetype"] != "bdist_wheel" or row["yanked"] is True:
            continue
        digest = row["digests"]["sha256"]
        require(row["yanked"] is False and re.fullmatch("[a-f0-9]{64}", digest), "invalid wheel metadata")
        if locked and digest not in item["hashes"]:
            continue
        hashes.add(digest)
        dates.append(timestamp(row["upload_time_iso_8601"]))
        if supports(row["requires_python"], item["python"]):
            covered.update(targets(item, release, row["filename"]))
    require(not locked or set(item["hashes"]) == hashes, "unverified or yanked locked wheel")
    require(covered == set(item["platforms"]), "missing compatible Linux wheel")
    return utc(max(dates))


def discover(item):
    name, current = item["name"], item["current"]
    require(normalize(name) == name, "invalid distribution")
    url = f"https://pypi.org/pypi/{name}/json"
    data = json.loads(registry.request(url))
    require(normalize(data["info"]["name"]) == name, "wrong PyPI project")
    releases = data["releases"]
    installed = wheels(item, current, releases[current], locked=True)
    latest = current
    if item["direct"]:
        # No older fallback if the newest stable release lacks suitable wheels.
        stable = [v for v, rows in releases.items() if re.fullmatch(VERSION, v)
                  and any(row["yanked"] is False for row in rows)]
        latest = max(stable, key=numeric)
        require(data["info"]["version"] == latest, "ambiguous PyPI release scheme")
    published = installed if latest == current else wheels(item, latest, releases[latest])
    return dict(latest=latest, source=url, lockedPublished=installed, published=published)
