"""Private, read-only progress feed across worktrees. Never relay command output."""
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import sys
from threading import Lock
import time

from registry import utc


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


class Feed:
    def __init__(self, folder, report):
        self.folder, self.report = folder, report
        self.started = time.time()
        self.recent = []
        self.sequence = 0
        self.tree = None
        self.decision = None
        if report.get("request"):
            prior = json.loads((folder / "progress.json").read_text())
            self.started = prior["started"]
            self.recent = prior["recent"]
            self.sequence = self.recent[-1]["sequence"]
            self.decision = prior["lastDecision"]

    def emit(self, phase, **details):
        now = time.time()
        event = dict(phase=phase, attempt=self.report.get("attempts", 0), **details)
        # Repeated identical CI observations refresh freshness, not phase duration.
        if not self.recent or self.recent[-1]["event"] != event:
            self.sequence += 1
            self.recent.append(dict(at=now, event=event, sequence=self.sequence))
            self.recent = self.recent[-12:]
            if phase == "investigation complete":
                self.decision = event
            print(json.dumps(dict(report=self.folder.name, at=utc(now), **event)),
                  file=sys.stderr, flush=True)
        fields = ("mode", "base", "cutoff", "counts", "pins", "pr", "head", "merged", "status", "error",
                  "request", "failure", "evidence", "notice", "diagnostic", "followUps", "agentUpdates",
                  "helperOverrides", "selectorReview", "runnerLifecycle", "majorReviews")
        data = {key: self.report[key] for key in fields if key in self.report}
        data.update(report=self.folder.name, started=self.started, observed=now,
                    recent=self.recent, cursor=f"{self.folder.name}:{self.sequence}",
                    worktree=self.tree, lastDecision=self.decision,
                    excludedIds=sorted(self.report.get("exclusions", {})))
        save(self.folder / "progress.json", data)


_feed = None


@contextmanager
def recording(folder, report):
    global _feed
    # Only the runner holds this report's lifetime lock. Readers can distinguish
    # an abrupt stop from a long command without acquiring the repository lock.
    with (folder / "running").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _feed = Feed(folder, report)
        try:
            event("validate investigation response" if report.get("request") else "starting")
            save(folder.parent / "latest.json", folder.name)
            yield
        finally:
            _feed = None


def event(phase, **details):
    if _feed:
        _feed.emit(phase, **details)


def worktree(path):
    if _feed:
        _feed.tree = str(path) if path else None


def track_lookups(items, lookup):
    """Surface slow registry batches without logging every request or URL."""
    pending = {item["id"] for item in items}
    lock = Lock()
    last = time.monotonic()

    def check(item):
        nonlocal last
        lookup(item)
        with lock:
            pending.remove(item["id"])
            now = time.monotonic()
            if pending and (now - last >= 10 or len(pending) == 1):
                event("check highest stable versions and publication dates", pins=len(items),
                      completed=len(items) - len(pending),
                      remainingIds=sorted(pending) if len(pending) <= 6 else None)
                last = now
    return check


def snapshot(state, after=None):
    latest = state / "latest.json"
    if not latest.exists():
        return {"status": "no-record", "cursor": "none"}
    name = json.loads(latest.read_text())
    if not name or Path(name).name != name or name == "..":
        raise ValueError("invalid progress report")
    folder = state / name
    with (folder / "running").open() as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            status = "running"
        else:
            status = "interrupted"
        data = json.loads((folder / "progress.json").read_text())
    data.setdefault("status", status)
    recent = data.pop("recent")
    current = recent[-1]
    now = time.time()
    end = now if data["status"] == "running" else data["observed"]
    data.update(current["event"], elapsedSeconds=int(end - data["started"]),
                phaseSeconds=int(end - current["at"]), lastObservationSecondsAgo=int(now - data["observed"]))
    for key in ("started", "observed"):
        data[key] = utc(data[key])
    data["events"] = [dict(at=utc(row["at"]), **row["event"]) for row in recent
                      if not after or not after.startswith(name + ":")
                      or row["sequence"] > int(after.split(":")[1])]
    attempt = folder / str(data["attempt"])
    for key, path in (("build", attempt / "build.log"), ("ageChecks", attempt / "age/checks.jsonl")):
        if path.is_file():
            stat = path.stat()
            data[key] = dict(bytes=stat.st_size, modifiedSecondsAgo=int(now - stat.st_mtime))
    return data


def listen(state, after=None, seconds=30):
    """Bounded wait for a new milestone; return fresh timings even during silence."""
    end = time.monotonic() + seconds
    while True:
        data = snapshot(state, after)
        remaining = end - time.monotonic()
        if data["cursor"] != after or remaining <= 0:
            return data
        time.sleep(min(0.5, remaining))
