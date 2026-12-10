"""Works out who was waiting on whom. Plain code, no AI, so every statement traces back to the recording."""


def find_waits(snaps):
    """Merge consecutive samples of one thread waiting on the same process into {pid, tid, on, state, start, end}."""
    waits, live = [], {}
    for s in snaps:
        now = {}
        for p in s["procs"]:
            for th in p["threads"]:
                if th["on"] is None:
                    continue
                key = (p["pid"], th["tid"], th["on"])
                w = live.get(key)
                if w is None:
                    w = {"pid": p["pid"], "tid": th["tid"], "on": th["on"], "start": s["t"]}
                    waits.append(w)
                w["end"], w["state"] = s["t"], th["state"]
                now[key] = w
        live = now
    return waits


def analyze(trigger, snaps):
    """Find the process at the root of the failure and everything that was stuck behind it."""
    first = snaps[0]["t"]
    names = {p["pid"]: p["name"] for s in snaps for p in s["procs"]}
    memory = {}  # pid -> [(t, kb)]
    for s in snaps:
        for p in s["procs"]:
            memory.setdefault(p["pid"], []).append((s["t"], p["mem_kb"]))
    waits = find_waits(snaps)
    root, at, deadlock = trigger["pid"], trigger["t"], False
    if trigger["kind"] == "crash" and root in memory:
        # Waiters are released when a process dies, so look at its last living moment. The release can come just before
        # the process is gone, so if nobody waits there, look one sample earlier.
        times = [t for t, _ in memory[root]][-2:]
        waited = [t for t in times if any(w["on"] == root and w["start"] <= t <= w["end"] for w in waits)]
        at = (waited or times)[-1]
    active = [w for w in waits if w["start"] <= at <= w["end"]]

    def newest_trouble(w):
        # Threads that waited for the whole recording are usually idle by design, so they come last.
        return (w["start"] == first, w["start"])

    if trigger["kind"] == "silent":
        active = [w for w in active if w["start"] > first]  # with no named victim, an idle wait must not take the blame
        if active:
            root = min(active, key=newest_trouble)["pid"]
    if trigger["kind"] != "crash":
        # shortcut: follows one wait per process, use per-thread links when servers have several workers
        seen = {root}
        while mine := [w for w in active if w["pid"] == root]:
            root = min(mine, key=newest_trouble)["on"]
            if root in seen:
                deadlock = True
                break
            seen.add(root)

    links, reached = [], [root]
    for pid in reached:  # grows while iterating: breadth-first over everyone stuck behind the root
        for w in active:
            if w["on"] == pid:
                links.append(w)
                if w["pid"] not in reached:
                    reached.append(w["pid"])

    states = [th["state"] for s in snaps if s["t"] == at for p in s["procs"] if p["pid"] == root for th in p["threads"]]
    return {"trigger": trigger, "root": root, "root_states": states, "deadlock": deadlock, "chain": reached,
            "links": links, "waits": waits, "memory": memory, "names": names, "start": first, "end": snaps[-1]["t"]}


def grew(points):
    return points[0][1] > 0 and points[-1][1] > 1.5 * points[0][1]


def mb(kb):
    return f"{kb / 1024:.0f} MB"


def facts(a):
    """The findings as sentences: memory first, then events in the order they happened."""
    def name(pid):
        return a["names"].get(pid, f"pid {pid}")

    out = []
    for pid in a["chain"]:
        points = a["memory"].get(pid)
        if points and grew(points):
            out.append(f"{name(pid)} memory grew from {mb(points[0][1])} to {mb(points[-1][1])}.")
    for w in sorted(a["links"], key=lambda w: w["start"]):
        when = "Since before the recording" if w["start"] == a["start"] else f"At {w['start']:.1f}s"
        what = (f"started waiting for a lock held by {name(w['on'])}" if w["state"] == "MUTEX"
                else f"started waiting on {name(w['on'])} and got no reply")
        out.append(f"{when}, {name(w['pid'])} {what}.")
    trig, root = a["trigger"], name(a["root"])
    if trig["kind"] == "crash":
        out.append(f"At {trig['t']:.1f}s, {root} crashed ({trig['signal']}).")
        return out
    if trig["kind"] == "freeze":
        out.append(f"At {trig['t']:.1f}s, {name(trig['pid'])} was declared frozen.")
    else:
        out.append(f"At {trig['t']:.1f}s, the whole system went silent.")
    if a["deadlock"]:
        out.append("The processes were waiting on each other in a circle (deadlock).")
    elif a["links"]:
        out.append(f"The chain starts at {root}: it stopped answering while it was waiting on no other process "
                   f"(thread states: {', '.join(a['root_states']) or 'not recorded'}).")
    else:
        out.append("No process had got stuck waiting on another before that moment.")
    return out


def timeline(a, min_wait=0.5):
    """Every notable event as (time, text).

    Waits shorter than `min_wait` are normal traffic, and waits that were there from the start but are not part of the
    failure are idle by design. Both are left out.
    """
    def name(pid):
        return a["names"].get(pid, f"pid {pid}")

    events = [(w["start"], f"{name(w['pid'])} waits on {name(w['on'])} ({w['end'] - w['start']:.1f}s)")
              for w in a["waits"]
              if w["end"] - w["start"] >= min_wait and (w["start"] > a["start"] or w in a["links"])]
    for pid, points in a["memory"].items():
        mark = points[0][1]
        for t, kb in points:
            if mark and kb >= 2 * mark:
                mark = kb
                events.append((t, f"{name(pid)} memory doubled to {mb(kb)}"))
    trig = a["trigger"]
    events.append((trig["t"], {"crash": f"{name(trig['pid'])} CRASHED ({trig.get('signal')})",
                               "freeze": f"{name(trig['pid'])} declared FROZEN",
                               "silent": "SYSTEM WENT SILENT"}[trig["kind"]]))
    return sorted(events, key=lambda e: e[0])
