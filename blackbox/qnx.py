"""Records a QNX 8.0 system over SSH. Everything here runs on the PC; the target only needs its own commands.

One SSH connection runs a small shell loop on the target. Thread states come from `pidin`, memory from /proc, and
crashes from the core files that `dumper` writes.
"""

import os
import re
import shlex
import subprocess
import time

PAGE_KB = 4
GRACE = 10.0  # seconds to wait for a core file after a process disappears

# pidin codes: %a pid, %b tid, %J state, %B what the thread is blocked on, %n program, %A arguments.
LOOP = """n=0
while :; do
  echo @threads; pidin -F '%a|%b|%J|%B|%n'
  if [ $((n % 10)) -eq 0 ]; then echo @args; pidin -F '%a|%A'; fi
  echo @memory; grep as_stats.rss /proc/[0-9]*/vmstat 2>/dev/null
  echo @cores; ls -l {cores} 2>/dev/null
  echo @end
  n=$((n + 1)); sleep {delay} || sleep 1
done
"""


def connect(host, port, hz, cores, key=None):
    """Yield live snapshots until the connection ends."""
    # The keep-alive makes ssh exit a few seconds after the target goes silent.
    cmd = ["ssh", "-p", str(port), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
           "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=2", "-o", "LogLevel=ERROR",
           *(["-i", key] if key else []), host, LOOP.format(cores=shlex.quote(cores), delay=1 / hz)]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, encoding="utf-8", errors="replace")
    try:
        yield from snapshots(proc.stdout)
    finally:
        proc.terminate()
        proc.stdout.close()
        proc.wait()


def snapshots(lines, clock=time.monotonic):
    """Turn the loop's output into snapshots. A sample cut off by a dying target is dropped."""
    start, t = None, 0.0
    part, section = {}, None
    scripts = {}  # pid -> script name, for Python programs
    names = {}  # pid -> (program, display name)
    gone = {}  # pid -> time it disappeared
    old_cores = None
    for line in lines:
        line = line.rstrip("\r\n")
        if not line.startswith("@"):
            if section:
                part[section].append(line)
            continue
        section = line
        part[section] = []
        if section == "@threads":
            start = clock() if start is None else start
            t = round(clock() - start, 2)
        if section != "@end":
            continue

        scripts.update(parse_args(part.get("@args", [])))
        threads, programs = parse_threads(part.get("@threads", []))
        if not threads:  # stop loudly, or every process would look as if it had died
            raise SystemExit("pidin gave no usable output. Are you root on the target?")
        memory = parse_memory(part.get("@memory", []))
        cores = {c for c in part.get("@cores", []) if ".core" in c}
        old_cores = cores if old_cores is None else old_cores
        part, section = {}, None

        for pid, program in programs.items():
            names[pid] = (program, scripts.get(pid, program) if program.startswith("python") else program)
            gone.pop(pid, None)
        for pid in names:
            if pid not in threads:
                gone.setdefault(pid, t)
        crashed = []
        for line in sorted(cores - old_cores):  # whole `ls -l` lines, because dumper reuses file names
            core = line.split()[-1]
            victim = next((p for p in gone if core_matches(core, p, names[p][0])), None)
            if victim is not None:
                crashed.append({"pid": victim, "signal": "core file " + core})
                old_cores.add(line)
                del gone[victim], names[victim]
                scripts.pop(victim, None)
        for pid in [p for p, when in gone.items() if t - when > GRACE]:
            del gone[pid], names[pid]
            scripts.pop(pid, None)

        yield {"t": t, "crashed": crashed,
               "procs": [{"pid": p, "name": names[p][1], "mem_kb": memory.get(p, 0), "threads": th}
                         for p, th in threads.items() if names[p][0] != "pidin"]}


def parse_threads(lines):
    """Return ({pid: [thread, ...]}, {pid: program}). The header and unknown lines are skipped."""
    threads, programs = {}, {}
    for line in lines:
        f = [x.strip() for x in line.split("|", 4)]
        if len(f) < 5 or not f[0].isdigit() or not f[1].isdigit():
            continue
        pid, tid, state, blocked = int(f[0]), int(f[1]), f[2], f[3]
        on = None
        if state in ("SEND", "REPLY"):
            m = re.match(r"\d+", blocked)
            # Waiting on pid 1, the kernel process, is routine: a parent waiting for its child looks like that.
            on = int(m.group()) if m and m.group() != "1" else None
        elif state == "MUTEX":
            # "pid-tid #times" names the holder; a bare address does not.
            m = re.match(r"(\d+)-\d+", blocked)
            # shortcut: locks inside one process are not followed, add thread-level links if that is needed
            on = int(m.group(1)) if m and int(m.group(1)) != pid else None
        threads.setdefault(pid, []).append({"tid": tid, "state": state, "on": on})
        programs[pid] = os.path.basename(f[4]) or f"pid-{pid}"
    return threads, programs


def parse_args(lines):
    """Return {pid: script name} for Python programs, which would otherwise all be called python3."""
    scripts = {}
    for line in lines:
        pid, _, args = line.partition("|")
        words = args.split()
        if pid.strip().isdigit() and len(words) > 1 and not words[1].startswith("-"):
            scripts[int(pid)] = os.path.basename(words[1]).removesuffix(".py")
    return scripts


def parse_memory(lines):
    """Return {pid: resident KB}. vmstat counts pages: `/proc/7/vmstat:as_stats.rss=0x1a7 (1.652MB)`."""
    found = (re.match(r"/proc/(\d+)/vmstat:\s*as_stats\.rss=0x([0-9a-fA-F]+)", line) for line in lines)
    return {int(m.group(1)): int(m.group(2), 16) * PAGE_KB for m in found if m}


def core_matches(core, pid, program):
    stem = core.split(".core")[0]
    # pidin may say python3.13 while the core is named python3, or the other way round
    return str(pid) in re.findall(r"\d+", core) or stem.startswith(program) or program.startswith(stem)
