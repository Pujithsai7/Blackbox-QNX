import argparse
import sys
from contextlib import closing
from pathlib import Path

from blackbox import pc, qnx, sim
from blackbox.analyze import analyze, facts, timeline
from blackbox.explain import explain, problems
from blackbox.recorder import load, record
from blackbox.report import render


SIMULATED = "simulated, not from a real QNX system"


def main():
    ap = argparse.ArgumentParser(prog="blackbox", description="Flight recorder for QNX systems")
    sub = ap.add_subparsers(dest="cmd", required=True)

    rec = sub.add_parser("record", help="record until something fails, then save the last 60 seconds")
    rec.add_argument("file")
    src = rec.add_mutually_exclusive_group()
    src.add_argument("--scenario", choices=sim.SCENARIOS, default="crash", help="simulated failure (default: crash)")
    src.add_argument("--pc", choices=["crash", "freeze"], help="live demo: real processes that fail on this PC")
    src.add_argument("--ssh", metavar="USER@HOST", help="record a QNX 8.0 system over SSH")
    rec.add_argument("--port", type=int, default=22, help="SSH port")
    rec.add_argument("--key", help="SSH private key file, if it is not your default one")
    rec.add_argument("--watch", nargs="*", help="processes whose freeze or disappearance triggers a save")
    rec.add_argument("--freeze-after", type=float, default=5.0, help="seconds without an answer that count as frozen")
    rec.add_argument("--hz", type=float, default=2.0, help="samples per second on QNX")
    rec.add_argument("--cores", default="/data/var/dumper", help="folder on the target where dumper writes core files")

    rep = sub.add_parser("replay", help="show the timeline and the chain of events")
    rep.add_argument("file")
    rep.add_argument("--html", metavar="FILE", help="also write a visual report")
    rep.add_argument("--ai", action="store_true", help="add an AI explanation (needs a model, see README)")

    demo = sub.add_parser("demo", help="run every simulated failure and write a visual report for each")
    demo.add_argument("--out", default="reports")
    demo.add_argument("--ai", action="store_true", help="add an AI explanation to each report")
    args = ap.parse_args()

    if args.cmd == "record":
        cmd_record(args)
    elif args.cmd == "replay":
        replay(args.file, args.html, args.ai)
    else:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        for name, sc in sim.SCENARIOS.items():
            print(f"=== {name}: {sc['about']}\n")
            file = out / f"{name}.jsonl"
            record(sim.run(name), file, watch=sc["watch"], origin=SIMULATED)
            replay(file, out / f"{name}.html", args.ai, sc["about"])
            print()


def cmd_record(args):
    watch = args.watch or []
    if args.ssh:
        source, origin = show(qnx.connect(args.ssh, args.port, args.hz, args.cores, args.key), watch), "recorded live from a QNX system"
        if not watch:
            print("No --watch given: crashes are saved, freezes are not.", file=sys.stderr)
        print("Recording. It saves and stops at the first failure.", file=sys.stderr)
    elif args.pc:
        source, watch, origin = show(pc.run(args.pc), pc.NAMES), watch or ["brake_controller"], "real processes on a PC, not QNX"
    else:
        source, origin = sim.run(args.scenario), SIMULATED
        watch = watch or sim.SCENARIOS[args.scenario]["watch"]
    try:
        with closing(source):
            trigger = record(source, args.file, watch=watch, freeze_after=args.freeze_after, origin=origin)
    except KeyboardInterrupt:
        sys.exit("Stopped, nothing saved.")
    if not trigger:
        sys.exit("No data arrived, so nothing was saved.")
    print(f"{trigger['kind']} at {trigger['t']:.1f}s, saved to {args.file}")


def show(source, only):
    """Pass snapshots on, printing one status line per second: the processes in `only` and whoever they wait for."""
    second = -1
    with closing(source):
        for snap in source:
            if int(snap["t"]) > second:
                second = int(snap["t"])
                procs = {p["pid"]: p for p in snap["procs"]}
                shown = [pid for pid in procs if procs[pid]["name"] in only]
                texts = []
                for pid in shown:  # grows while iterating, to follow the chain
                    waits = [th["on"] for th in procs[pid]["threads"] if th["on"] in procs]
                    shown += [on for on in waits if on not in shown]
                    texts.append(f"{procs[pid]['name']} {procs[pid]['mem_kb'] // 1024} MB"
                                 + "".join(f" -> waiting on {procs[on]['name']}" for on in waits))
                print(f"{snap['t']:5.1f}s  " + ("   ".join(texts) or f"{len(procs)} processes"), flush=True)
            yield snap


def replay(file, html, ai, about=""):
    a = analyze(*load(file))
    found = facts(a)
    print(f"Data: {a['trigger'].get('origin', 'unknown source')}\n")
    print("TIMELINE")
    for t, text in timeline(a):
        print(f"  {t:6.1f}s  {text}")
    print("\nCHAIN OF EVENTS")
    for f in found:
        print(f"  {f}")
    text, flags = None, []
    if ai:
        try:
            text = explain(found)
            root = None if a["deadlock"] else a["names"].get(a["root"])
            flags = problems(text, found, a["names"].values(), root)
            print(f"\nAI INVESTIGATOR\n{text}")
            if flags:
                print(f"\n  WARNING, do not rely on this text: {'; '.join(flags)}.")
        except OSError as e:  # unreachable, refused, timed out or an HTTP error
            print(f"\nAI explanation unavailable: {e}", file=sys.stderr)
    if html:
        Path(html).write_text(render(a, about, text, flags), encoding="utf-8")
        print(f"\nReport: {html}")


if __name__ == "__main__":
    main()
