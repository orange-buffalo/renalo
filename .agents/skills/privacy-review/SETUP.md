# Check what you're about to share

Use Python 3.9+ and Git 2.31+ on `PATH`. The check runs offline with the
standard library. Run it from the repository root. Use a reviewed copy of
the script and rules, especially when checking an untrusted branch.
Use a trusted Git installation, clone configuration and object store.
The scanner disables hooks, replacement refs, external diffs and lazy
fetches. It rejects object alternate files. It is not a sandbox for
untrusted Git configuration, filesystem state or malicious archives.

```sh
python3 -IB .agents/skills/privacy-review/scan.py --staged
python3 -IB .agents/skills/privacy-review/scan.py --tree
python3 -IB .agents/skills/privacy-review/scan.py --history
python3 -IB .agents/skills/privacy-review/test_scan.py
```

`--staged` reads changed index paths and blobs, including symlink targets,
without following them. It excludes unstaged edits. `--tree` checks the
complete committed HEAD snapshot. `--history` checks commits reachable
from local refs and HEAD, including author, committer, messages, changed
paths, historical blobs, ref names and annotated tag objects. It does not
fetch missing refs, inspect remote-only data, reflogs or dangling objects.
`--outgoing BASE_SHA [--tip TIP_SHA]` checks commits reachable from the tip
(default HEAD) but not the verified base. Use full commit IDs. Both history
modes require a non-shallow clone. Git modes also check the current branch.

Use `--text` with nonempty standard input for messages and publication
fields. Avoid passing private material in command arguments. Use `--artifact
FILE` for a regular file or ZIP, TAR, TGZ, TAR.GZ, TAR.XZ or TAR.BZ2 archive.
Review trusted build outputs only. Members are read in memory, never
extracted. Limits: 16 MiB per object, file or input, four nested containers,
10,000 entries and 128 MiB of cumulative archive data including the input.
For larger outputs inspect the complete expanded file set and metadata
separately in a suitable environment. Git blobs are not unpacked.

## Optional private terms

Keep a restricted JSON file outside every checkout and export. Use an array
of nonempty literal strings (at least three characters each), for example
`["fixture-only-machine", "demo.private.invalid"]`. Add `--private` followed
by its absolute path to each command that runs `scan.py`. Terms are matched
case-insensitively, not interpreted as regular expressions. Missing or
invalid supplied files stop the check. Never put private terms in the
shared `rules.json`, test fixtures or reports.

## Interpret the result

- `0`: no match in scope. Complete the contextual checks in `SKILL.md`.
- `1`: blocker (including a private term). Resolve before sharing.
- `2`: incomplete or invalid invocation. Check the inputs and rerun.
- `3`: review needed, including ambiguous assignments, personal data,
  private networks, sensitive filenames, binary content or external data.

Each finding lists severity, category, opaque location and first matching
line per category per object (`0` when unavailable). Blob IDs follow a
colon. In a private local terminal, match these prefixes to the object IDs
in `git ls-files --stage`, `git ls-tree -r HEAD` or `git rev-list --objects
--all HEAD`. A path or archive ID is the first 16 hex characters of SHA-256
over the original name bytes. Never paste these commands' raw output into
shared logs. Repeated Git objects are inspected once. Normalized line
numbers may differ for escaped data.

The built-in rules cover selected token formats, private key headers,
authorization fields and common environment disclosures. They are not
comprehensive. Inspect unsupported encodings, encrypted data, other
archives, images, submodules and large-file content separately. This
skill installs no Git hooks. A manual Git command does not invoke it.
