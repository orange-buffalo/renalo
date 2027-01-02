"""Single-root Bun v1 and v2 text locks backed exclusively by public npm."""
import json
import math
import re
import time

import electron
from registry import npm_evidence, parallel, require, timestamp


def lock(folder):
    text = (folder / "bun.lock").read_text()
    data = json.loads(re.sub(r",(\s*[\]}])", r"\1", text))
    version = data["lockfileVersion"]
    require(type(version) is int and version in (1, 2) and list(data["workspaces"]) == [""],
            "unsupported Bun lock format or workspace")
    packages = {}
    for key, row in data["packages"].items():
        require(len(row) == 4 and row[1] == "" and row[3].startswith("sha512-"),
                f"unsupported Bun source or hash for {key}")
        name, version = row[0].rsplit("@", 1)
        require(name and version, f"unsupported Bun package {key}")
        packages[key] = (name, version, row[3])
    return packages


def scan(root, path, report=None):
    manifest = json.loads((root / path / "package.json").read_text())
    resolved = lock(root / path)
    direct_electron = False
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        for name, spec in manifest.get(section, {}).items():
            match = re.fullmatch(r"([~^]?)(\d+\.\d+\.\d+)", spec)
            require(match and resolved[name][0] == name, f"unsupported Bun spec {name}: {spec}")
            item = dict(kind="bun", path=path, section=section, name=name, spec=spec,
                        current=resolved[name][1], id=f"bun:{path}:{name}")
            if name == "electron":
                direct_electron = True
                item["integrity"] = resolved[name][2]
            yield item
    if report is not None and any(name == "electron" and (key != name or not direct_electron)
                                  for key, (name, _, _) in resolved.items()):
        report.setdefault("extensionsNeeded", []).append(dict(
            path=str((root / path / "bun.lock").relative_to(root)),
            source="Electron runtime outside the direct Bun dependency"))


def delta(before, after, cutoff):
    old = {(n, v): h for n, v, h in before.values()}
    fresh = set(after.values()) - set(before.values())
    for name, v, h in fresh:
        require(old.get((name, v), h) == h, f"changed integrity for {name}@{v}")
    checks = parallel(lambda row: npm_evidence(*row), sorted(fresh))
    for row in checks:
        require(timestamp(row["published"]) <= cutoff, f"cooling {row}")
    return checks


def apply(root, items, cutoff, command):
    folder = root / items[0]["path"]
    manifest = folder / "package.json"
    before = lock(folder)
    pins = {i["name"] for i in items}
    unchanged = [i for i in scan(root, items[0]["path"]) if i["name"] not in pins]
    data = json.loads(manifest.read_text())
    files = {manifest, folder / "bun.lock"}
    for item in items:
        name = item["name"]
        if name == "electron":
            require(electron.verified(item, before[name], cutoff),
                    "missing or stale Electron archive verification")
        old = item["spec"]
        require(old == data[item["section"]][name], "stale manifest")
        data[item["section"]][name] = old.rstrip("0123456789.") + item["latest"]
        schema = folder / "biome.json"
        if name == "@biomejs/biome" and schema.exists():
            schema.write_text(schema.read_text().replace(
                f"/schemas/{item['current']}/", f"/schemas/{item['latest']}/"))
            files.add(schema)
    manifest.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    expected = {path: path.read_bytes() for path in files if path.name != "bun.lock"}
    age = math.ceil(time.time() - cutoff)
    command(["bun", "install", "--lockfile-only", "--ignore-scripts",
             f"--minimum-release-age={age}"], folder, {})
    after = lock(folder)
    for key, row in after.items():
        if row[0] == "electron" and row != before.get(key):
            require(key == "electron" and key in pins, "unverified Electron runtime in resolved graph")
    for path, content in expected.items():
        require(path.read_bytes() == content, f"Bun modified verified input {path}")
    for item in unchanged:
        name = item["name"]
        require(after[name] == before[name], "unexpected change to deferred direct dependency " + name)
    for item in items:
        require(after[item["name"]][:2] == (item["name"], item["latest"]),
                "unexpected Bun resolution " + item["name"])
        if item["name"] == "electron":
            require(after["electron"][2] == item["electronIntegrity"], "Electron package changed after scan")
    checks = delta(before, after, cutoff)
    return {str(p.relative_to(root)) for p in files}, dict(packages=len(after), evidence=checks)
