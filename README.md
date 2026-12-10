# Black Box for QNX

A flight recorder for QNX 8.0 systems. It keeps the last 60 seconds of every process, thread, message wait and
memory change. When something crashes or freezes, it saves that recording, replays the moments before the failure
as a timeline, and an AI explains the cause the way an accident investigator would.

A crash file shows the moment one program died. Black Box shows the chain of events that led there:

```
logger memory grew from 20 MB to 57 MB.
At 8.4s, sensor started waiting on logger and got no reply.
At 8.4s, brake_controller started waiting on sensor and got no reply.
At 12.5s, logger crashed.
```

That matters most in cars and medical devices, where the part that fails is often not the part at fault.

## What has been tested

| Part | Status |
|---|---|
| Recorder, chain analysis, replay, report | Tested |
| Live demo on a PC (`--pc`) | Tested. Real processes that block on each other and crash, but not on QNX. |
| Five scenarios (`demo`) | Tested on **simulated data** |
| Recording QNX 8.0 over SSH (`--ssh`), `qnx_demo.py` | Tested on QNX 8.0 (x86_64, QEMU): a crash, a hang, a deadlock, and the whole machine going silent (paused from outside). The recordings are in [`examples/`](examples). |

Every report states where its data came from.

## How it uses QNX

QNX programs mostly talk by sending messages and waiting for the reply. The kernel knows exactly which process each
blocked thread is waiting for, so a failure can be followed from the symptom back to its source. Black Box reads:

| What | From |
|---|---|
| Thread states, and who each thread waits for (SEND, REPLY, MUTEX) | `pidin -F` |
| Resident memory of each process | `/proc/<pid>/vmstat` |
| Crashes | Core files written by `dumper` |

All of this is in [`blackbox/qnx.py`](blackbox/qnx.py). Black Box runs on the PC and needs nothing installed on the
target. [`qnx_demo.py`](qnx_demo.py) runs on QNX and uses its message passing directly: `name_attach`, `name_open`,
`MsgSend`, `MsgReceive` and `MsgReply`.

## Build and run

| | |
|---|---|
| QNX version | QNX SDP 8.0, free non-commercial licence |
| Target | x86_64 virtual machine in QEMU, made with `mkqnximage` |
| Toolchain | Python 3.9 or newer on the PC. No compiler needed: the project is pure Python with no dependencies. |

Set up the QNX machine with [docs/qnx-setup.md](docs/qnx-setup.md). Then start the recorder on the PC:

```
python -m blackbox record car.jsonl --ssh root@127.0.0.1 --port 2222 --key .vm/id_qnx --watch brake_controller
```

Start the failing demo on QNX, and look at the result when the recorder stops:

```
ssh -i .vm/id_qnx -p 2222 root@127.0.0.1 python3 /tmp/qnx_demo.py crash
python -m blackbox replay car.jsonl --html car.html
```

Open `car.html` and choose **Replay**.

- `--watch` names the critical processes. Black Box saves when one of them gets no answer for 5 seconds or
  disappears. Any other process is saved when it leaves a core file.
- `--cores` is the folder where `dumper` writes core files (default `/data/var/dumper`, as on images made with
  `mkqnximage`). `--key` is only needed when the target does not accept your default SSH key.
- The recording lives on the PC, so it survives even if the whole target dies.

Use `freeze` or `deadlock` instead of `crash` for the other failures. [`examples/`](examples) holds our own recordings
from QNX 8.0 and their reports. `python -m blackbox replay examples/qnx-crash.jsonl` works without QNX.

### Without QNX

```
python -m blackbox record live.jsonl --pc crash
python -m blackbox replay live.jsonl --html live.html
python -m blackbox demo
python -m unittest
```

The first command runs three real processes on this PC that fail like the QNX demo. `demo` writes reports for five
simulated failures, including a deadlock and an infusion pump, into `reports/`.

## AI explanation

Add `--ai` to `replay` or `demo`. By default it asks a local [Ollama](https://ollama.com) running
`qwen2.5-coder:7b`, so nothing leaves the PC. **A local model can use all of the CPU while it answers.** To use a
hosted OpenAI-compatible service instead, set the environment variables `BLACKBOX_LLM_URL` (ending in `/v1`),
`BLACKBOX_LLM_MODEL` and `BLACKBOX_LLM_KEY`. A hosted service receives the process names and findings.

The AI only writes up facts that plain code has already established. Its text is then checked: a number, process,
wait or deadlock that is not in the facts, memory growth presented as the cause, or a probable cause that does not name
the process where the chain starts, puts a warning on the report. In testing, a small local model really did call a plain hang a "deadlock", which is
why the check exists. It cannot judge everything, so the chain of events is the result to rely on.

## Files

| File | Job |
|---|---|
| `blackbox/qnx.py` | Records a QNX 8.0 system over SSH |
| `blackbox/pc.py`, `blackbox/sim.py` | Live demo on a PC, and simulated failures |
| `blackbox/recorder.py` | 60-second buffer, failure triggers, save and load |
| `blackbox/analyze.py` | Works out who waited on whom and where the chain starts. No AI. |
| `blackbox/explain.py` | AI write-up and its fact check |
| `blackbox/report.py` | Visual report: one web page without scripts |
| `qnx_demo.py` | Three QNX processes that fail on purpose |
| `vm.py` | Starts the QNX virtual machine on a PC |
| `bench.py`, `test_blackbox.py` | Cost measurement and tests |

## Cost

Measured with `bench.py` on the development PC, for 100 processes with 4 threads each, sampled twice a second:
16 MB of memory for the 60-second buffer, 2.7 MB when saved, and 0.04% of one CPU core. On the QNX side, one
sample (119 threads) takes about 0.2 seconds in our emulated virtual machine, which limits it to about 1 sample per
second there. Real hardware has not been measured.

## Known limits

- Waits shorter than the time between samples (0.5s by default, about 0.9s on our emulated QNX) are missed. A process that is caught waiting in
  every sample looks frozen, even if each wait was a new, short one.
- Locks between threads of the same process are not followed.
- Black Box stops after the first failure, so start it again for the next one.
- A lost network connection looks the same as a target that went silent.
- QNX describes `/proc` as meant for debugging and not for production
  ([source](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.prog/topic/process_proc_filesystem.html)),
  so this is a tool for development and testing.

QNX's [`tracelogger -r`](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/t/tracelogger.html)
can already keep recent kernel events in a ring buffer. Black Box adds the automatic save at the moment of failure,
the chain from symptom to source, and an explanation anyone on the team can read.

## Licence

[MIT](LICENSE)
