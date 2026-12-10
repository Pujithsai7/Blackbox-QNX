"""Measures what the recorder costs on the machine that keeps the recording: python bench.py"""

import tempfile
import time
import tracemalloc
from pathlib import Path

from blackbox.recorder import load, record

PROCS, THREADS, HZ, SECONDS = 100, 4, 2, 120


def system():
    for i in range(SECONDS * HZ):
        yield {"t": i / HZ, "crashed": [],
               "procs": [{"pid": p, "name": f"proc{p}", "mem_kb": 1000 + i,
                          "threads": [{"tid": t, "state": "REPLY", "on": p + 1} for t in range(THREADS)]}
                         for p in range(PROCS)]}


with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "bench.jsonl"
    snaps = list(system())
    start = time.process_time()
    record(snaps, path, watch=["proc1"], freeze_after=10 ** 9)
    cpu = time.process_time() - start
    size = path.stat().st_size
    del snaps
    tracemalloc.start()
    kept = load(path)
    ram = tracemalloc.get_traced_memory()[0]

print(f"{PROCS} processes, {THREADS} threads each, {HZ} samples per second")
print(f"60-second buffer: {ram / 1e6:.0f} MB of memory, {size / 1e6:.1f} MB when saved")
print(f"CPU: {cpu / SECONDS * 100:.2f}% of one core, including the final save")
