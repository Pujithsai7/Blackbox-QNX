"""Live demo without QNX: three real processes on this PC that block on each other until one really fails.

They run the same code as qnx_demo.py. Only the messages differ: pipes instead of QNX messages, and each process
notes who it is waiting for in shared memory, which on QNX the kernel reports by itself.
"""

import multiprocessing as mp
import os
import sys
import time

import qnx_demo

NAMES = ["brake_controller", "sensor", "logger"]


class PcIpc:
    """Same five calls as qnx_demo.QnxIpc."""

    def __init__(self, me, waiting, serve=None, server=None, server_pid=0):
        self.me, self.waiting, self.serve, self.server, self.server_pid = me, waiting, serve, server, server_pid

    def attach(self, name):
        return self.serve

    def open(self, name):
        return self.server

    def send(self, conn):
        self.waiting[self.me] = self.server_pid
        try:
            conn.send("data")
            conn.recv()
            return True
        except (EOFError, OSError):  # the server died
            return False
        finally:
            self.waiting[self.me] = 0

    def receive(self, conn):
        conn.recv()
        return conn

    def reply(self, conn):
        conn.send("ok")


def run(mode, hz=10):
    """Yield live snapshots of the three processes. mode is "crash" or "freeze"."""
    waiting = mp.Array("i", len(NAMES), lock=False)  # pid each process is waiting on, 0 for none
    sensor_end, brake_conn = mp.Pipe()
    logger_end, sensor_conn = mp.Pipe()
    procs = []
    try:
        # Servers first, because a client needs its server's pid.
        procs.append(_start(qnx_demo.logger, PcIpc(2, waiting, serve=logger_end), mode))
        procs.append(_start(qnx_demo.sensor, PcIpc(1, waiting, sensor_end, sensor_conn, procs[0].pid)))
        procs.append(_start(qnx_demo.brake, PcIpc(0, waiting, server=brake_conn, server_pid=procs[1].pid)))
        for conn in (sensor_end, brake_conn, logger_end, sensor_conn):
            conn.close()  # only the children may hold them, or a dead server would go unnoticed
        procs.reverse()  # same order as NAMES
        time.sleep(2)  # let Python finish loading, or its start-up memory looks like a leak
        start = time.monotonic()
        while True:
            t = round(time.monotonic() - start, 1)
            on = list(waiting)  # read before checking who is alive, because waiters are released at once
            snap = {"t": t, "procs": [], "crashed": []}
            for i, p in enumerate(procs):
                if p.exitcode is None:
                    snap["procs"].append({
                        "pid": p.pid, "name": NAMES[i], "mem_kb": _memory_kb(p),
                        "threads": [{"tid": 1, "state": "REPLY" if on[i] else "RUNNING", "on": on[i] or None}]})
                elif p.exitcode:
                    snap["crashed"].append({"pid": p.pid, "signal": f"exit code {p.exitcode & 0xFFFFFFFF:#x}"})
            yield snap
            time.sleep(1 / hz)
    finally:
        for p in procs:
            p.kill()


def _start(role, *args):
    p = mp.Process(target=role, args=args, daemon=True)
    p.start()
    return p


def _memory_kb(p):
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{p.pid}/statm") as f:
                return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") // 1024  # resident pages
        except (OSError, ValueError, IndexError):  # the process just exited
            return 0
    if sys.platform != "win32":
        return 0  # shortcut: memory is not measured on macOS, add it if the demo is shown there
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("peak", "working_set", "a", "b", "c", "d", "pagefile", "peak_pagefile")]

    c = Counters(cb=ctypes.sizeof(Counters))
    ok = ctypes.windll.kernel32.K32GetProcessMemoryInfo(wintypes.HANDLE(p.sentinel), ctypes.byref(c), c.cb)
    return c.working_set // 1024 if ok else 0
