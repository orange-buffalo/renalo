"""Prepare private evidence and validate a caller-supplied decision."""
import os
import re

from progress import save
from registry import require


def replacement(before, after):
    require(0 < len(before) <= 300 and len(after) <= 300
            and before.splitlines() == [before] and after.splitlines() == [after],
            "expected a single line")
    require(not re.search(r"""["'`@]|//|/\*|\*/""", before), "ambiguous source context")
    pattern = r"([a-zA-Z_][a-zA-Z_0-9]*)"
    original, updated = re.split(pattern, before), re.split(pattern, after)
    require(original[::2] == updated[::2] and len(original) == len(updated)
            and sum(a != b for a, b in zip(original, updated)) == 1,
            "expected a single identifier rename")
    index = next(i for i in range(1, len(original), 2) if original[i] != updated[i])
    require(original[index - 1].endswith(".") and (
        re.fullmatch(r"\s*import [\w.]+;?", before) or original[index + 1].startswith("(")),
        "expected a dotted import or method call")


def apply_edits(root, decision, editable, *, check_only=False):
    edits = decision["edits"]
    require(isinstance(edits, list) and 1 <= len(edits) <= 8, "invalid edit count")
    files = set()
    for edit in edits:
        name, before, after = (edit[k] for k in ("path", "before", "after"))
        require(name in editable, "outside editable sources")
        path = root / name
        require(path.resolve() == path and path.is_file(), "unsafe edit path")
        text = path.read_bytes().decode()
        replacement(before, after)
        lines = text.split("\n")
        require(lines.count(before) == 1, "ambiguous or stale edit")
        lines[lines.index(before)] = after
        if not check_only:
            path.write_text("\n".join(lines))
        files.add(name)
    return files


def prepare(root, folder, active, fixed, sources, editable):
    work = folder / "evidence"
    work.mkdir(mode=0o700)
    for name in sources:
        path = root / name
        require(path.resolve() == path and path.is_file(), "unsafe source path")
        dest = work / "source" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(path.read_bytes())
    with (folder / "build.log").open("rb") as log:
        log.seek(max(0, os.fstat(log.fileno()).st_size - 96000))
        text = log.read().decode(errors="replace")
    text = re.sub(r"(?i)(?:bearer |(?:password|token|secret|api[_-]?key)\s*[:=]\s*)\S+"
                  r"|gh[pousr]_\w+|github_pat_\w+|sk-[\w-]+", "[redacted]", text)
    (work / "failure.txt").write_text(text)
    save(work / "updates.json", dict(active={i["id"]: [i["current"], i["latest"]] for i in active},
                                     alreadyFixed=sorted(fixed), editable=sorted(editable)))


def validate(result, active, fixed, allow_fix):
    require(isinstance(result.get("reason"), str) and 0 < len(result["reason"].strip()) <= 500,
            "missing diagnosis")
    action = result["action"]
    require(action in ("fix", "exclude", "stop"), "unknown decision")
    fields = {"action", "reason"}
    if action != "stop":
        fields.add("id")
        require(result["id"] in {i["id"] for i in active}, "not an active dependency")
    if action == "fix":
        fields.add("edits")
        require(allow_fix and result["id"] not in fixed, "invalid or repeated fix")
    require(set(result) == fields, "invalid decision fields")
