"""Keeps the last 60 seconds of snapshots and saves them when a process crashes, freezes, or the system goes silent.

A source is any iterable of snapshots, oldest first (see qnx.py, pc.py and sim.py):
{"t": seconds,
 "procs": [{"pid", "name", "mem_kb", "threads": [{"tid", "state", "on"}]}],
 "crashed": [{"pid", "signal"}]}
`on` is the pid a blocked thread waits for, otherwise None.
"""

import json
import os
from collections import deque


def record(source, path, watch=(), freeze_after=5.0, window=60.0, origin="unknown source"):
    """Record until something fails, save the window to `path` and return the trigger.

    Only processes named in `watch` can trigger a freeze: many healthy QNX threads stay blocked forever.
    A watched process that disappears also counts as a crash, because not every crash leaves a core file.
    If the source ends without a failure, the system went silent and that is saved too.
    Returns None only if the source gave nothing at all. `origin` says where the data came from, for the report.
    """
    ring = deque()
    blocked = {}  # (pid, tid) -> (pid waited for, since)
    alive = {}  # watched pid -> name
    for snap in source:
        ring.append(snap)
        while ring[0]["t"] < snap["t"] - window:
            ring.popleft()
        trigger = _crash(snap, alive, watch) or _freeze(snap, blocked, watch, freeze_after)
        if trigger:
            break
    else:
        if not ring:
            return None
        trigger = {"kind": "silent", "pid": None, "t": ring[-1]["t"]}
    trigger["origin"] = origin
    save(path, trigger, ring)
    return trigger


def _crash(snap, alive, watch):
    for c in snap["crashed"]:
        return {"kind": "crash", "pid": c["pid"], "signal": c["signal"], "t": snap["t"]}
    now = {p["pid"]: p["name"] for p in snap["procs"] if p["name"] in watch}
    for pid in alive:
        if pid not in now:
            return {"kind": "crash", "pid": pid, "signal": "disappeared, no core file", "t": snap["t"]}
    alive.update(now)


def _freeze(snap, blocked, watch, freeze_after):
    now = {}
    for p in snap["procs"]:
        if p["name"] not in watch:
            continue
        for th in p["threads"]:
            if th["on"] is not None:
                key = (p["pid"], th["tid"])
                on, since = blocked.get(key, (None, None))
                now[key] = (th["on"], since if on == th["on"] else snap["t"])
    blocked.clear()
    blocked.update(now)
    for (pid, _), (_, since) in now.items():
        if round(snap["t"] - since, 6) >= freeze_after:
            return {"kind": "freeze", "pid": pid, "t": snap["t"]}


def save(path, trigger, snaps):
    """Write to a temp file first, so a power cut never leaves a half-written recording under the real name."""
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for row in (trigger, *snaps):
            f.write(json.dumps(row) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load(path):
    with open(path, encoding="utf-8") as f:
        trigger, *snaps = (json.loads(line) for line in f)
    return trigger, snaps
