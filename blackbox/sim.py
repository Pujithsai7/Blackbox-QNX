"""Simulated QNX systems that fail in different ways, so everything can be shown without QNX hardware."""

# Per process: mem (MB), optional leak (start second, MB per second), jump (second, MB),
# waits (process it talks to, second from which it gets no answer), hangs (second it stops serving).
SCENARIOS = {
    "crash": {
        "about": "Car: a leaking logger takes the brake controller down with it, then crashes",
        "watch": ["brake_controller"],
        "crash": ("logger", 14.0, "SIGSEGV"),
        "procs": {
            "brake_controller": {"mem": 2, "waits": ("sensor", 12.4)},
            "sensor": {"mem": 4, "waits": ("logger", 10.9)},
            "media_player": {"mem": 40, "jump": (8, 90)},  # red herring: grows, but nobody waits on it
            "logger": {"mem": 8, "leak": (4, 6), "hangs": 9.5},
        },
    },
    "freeze": {
        "about": "Car: the logger hangs and never dies, so there is no crash file at all",
        "watch": ["brake_controller"],
        "procs": {
            "brake_controller": {"mem": 2, "waits": ("sensor", 12.4)},
            "sensor": {"mem": 4, "waits": ("logger", 10.9)},
            "media_player": {"mem": 40, "jump": (8, 90)},
            "logger": {"mem": 8, "hangs": 9.5},
        },
    },
    "deadlock": {
        "about": "Car: gateway and diagnostics wait on each other, and the dashboard freezes",
        "watch": ["dashboard"],
        "procs": {
            "dashboard": {"mem": 30, "waits": ("gateway", 9.2)},
            "gateway": {"mem": 6, "waits": ("diagnostics", 8.1)},
            "diagnostics": {"mem": 5, "waits": ("gateway", 8.3)},
            "navigation": {"mem": 120},
        },
    },
    "pump": {
        "about": "Medical: a stuck storage driver freezes an infusion pump and its alarm",
        "watch": ["infusion_pump"],
        "procs": {
            "infusion_pump": {"mem": 3, "waits": ("drug_library", 16.0)},
            "alarm": {"mem": 1, "waits": ("infusion_pump", 17.5)},
            "drug_library": {"mem": 12, "waits": ("storage_driver", 15.2)},
            "patient_log": {"mem": 7, "waits": ("storage_driver", 15.6)},
            "storage_driver": {"mem": 5, "hangs": 15.0},
            "wifi": {"mem": 9, "leak": (2, 0.8)},
        },
    },
    "blackout": {
        "about": "The whole machine goes silent at once. The recording survives because it is kept elsewhere",
        "watch": [],
        "end": 11.0,
        "procs": {
            "steering": {"mem": 2, "waits": ("can_driver", 9.4)},
            "can_driver": {"mem": 3, "hangs": 9.0},
            "camera": {"mem": 60},
        },
    },
}


def run(name, hz=10):
    """Yield the snapshots of one scenario."""
    sc = SCENARIOS[name]
    pids = {proc: 1001 + i for i, proc in enumerate(sc["procs"])}
    victim, crash_at, signal = sc.get("crash", (None, float("inf"), None))
    first_stuck = min(p["waits"][1] for p in sc["procs"].values() if "waits" in p)
    for i in range(int(sc.get("end", 30) * hz)):
        t = i / hz
        routine = i % hz == 0 and t < first_stuck - 1  # healthy once-a-second message, answered within one sample
        procs = []
        for proc, p in sc["procs"].items():
            if proc == victim and t >= crash_at:
                continue
            target, stuck = p.get("waits", (None, float("inf")))
            waiting = target and (routine or stuck <= t < crash_at)  # QNX releases the waiters when a server dies
            state = "REPLY" if waiting else "RUNNING" if t >= p.get("hangs", float("inf")) else "RECEIVE"
            leak_from, rate = p.get("leak", (0, 0))
            jump_at, jump_to = p.get("jump", (float("inf"), 0))
            mem = jump_to if t >= jump_at else p["mem"] + max(0, t - leak_from) * rate
            procs.append({"pid": pids[proc], "name": proc, "mem_kb": int(mem * 1024),
                          "threads": [{"tid": 1, "state": state, "on": pids[target] if waiting else None}]})
        crashed = [{"pid": pids[victim], "signal": signal}] if t == crash_at else []
        yield {"t": t, "procs": procs, "crashed": crashed}
