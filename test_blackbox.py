import json
import os
import queue
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import qnx_demo
from blackbox import pc, qnx, sim
from blackbox.analyze import analyze, facts
from blackbox.explain import explain, problems
from blackbox.recorder import load, record
from blackbox.report import render


_real_logger = qnx_demo.logger  # kept, because on Linux the forked child still sees the patch


def fast_logger(ipc, mode):
    qnx_demo.FAIL_AFTER, qnx_demo.CRASH_AFTER = 3.0, 4.5
    _real_logger(ipc, mode)


def snap(t, waits, crashed=()):
    """waits: {pid: pid it waits on, a list of those (one per thread), or None}"""
    procs = [{"pid": p, "name": f"p{p}", "mem_kb": 1,
              "threads": [{"tid": i, "state": "REPLY" if on else "RUNNING", "on": on}
                          for i, on in enumerate(ons if isinstance(ons, list) else [ons])]}
             for p, ons in waits.items()]
    return {"t": t, "procs": procs, "crashed": list(crashed)}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "rec.jsonl"

    def investigate(self, source, watch=()):
        self.assertIsNotNone(record(source, self.path, watch=watch))
        return analyze(*load(self.path))

    def scenario(self, name):
        a = self.investigate(sim.run(name), sim.SCENARIOS[name]["watch"])
        links = [(a["names"][w["pid"]], a["names"][w["on"]], w["start"]) for w in a["links"]]
        return a, a["names"][a["root"]], links


class ScenarioTest(Base):
    def test_crash(self):
        a, root, links = self.scenario("crash")
        self.assertEqual((a["trigger"]["kind"], root), ("crash", "logger"))
        self.assertEqual(links, [("sensor", "logger", 10.9), ("brake_controller", "sensor", 12.4)])
        text = " ".join(facts(a))
        self.assertIn("At 12.4s, brake_controller started waiting on sensor", text)
        self.assertNotIn("media_player", text)  # the red herring stays out

    def test_freeze(self):
        a, root, _ = self.scenario("freeze")
        self.assertEqual((a["trigger"]["kind"], a["trigger"]["t"], root), ("freeze", 17.4, "logger"))

    def test_deadlock(self):
        a, _, links = self.scenario("deadlock")
        self.assertTrue(a["deadlock"])
        self.assertEqual({w[:2] for w in links},
                         {("dashboard", "gateway"), ("gateway", "diagnostics"), ("diagnostics", "gateway")})

    def test_pump_finds_every_victim(self):
        _, root, links = self.scenario("pump")
        self.assertEqual(root, "storage_driver")
        self.assertEqual({w[0] for w in links}, {"drug_library", "patient_log", "infusion_pump", "alarm"})

    def test_blackout(self):
        a, root, _ = self.scenario("blackout")
        self.assertEqual((a["trigger"]["kind"], root), ("silent", "can_driver"))


class RecorderTest(Base):
    def test_keeps_only_last_60_seconds(self):
        crash = snap(200, {}, [{"pid": 1, "signal": "SIGSEGV"}])
        record([snap(t, {1: None}) for t in range(200)] + [crash], self.path)
        _, snaps = load(self.path)
        self.assertEqual((snaps[0]["t"], snaps[-1]["t"]), (140, 200))

    def test_unwatched_wait_is_not_a_freeze(self):
        trigger = record([snap(t, {1: 2, 2: None}) for t in range(99)], self.path)
        self.assertEqual(trigger["kind"], "silent")

    def test_watched_process_that_disappears_is_a_crash(self):
        trigger = record([snap(0, {1: None}), snap(1, {})], self.path, watch=["p1"])
        self.assertEqual((trigger["kind"], trigger["pid"]), ("crash", 1))

    def test_waiters_released_just_before_the_crash_still_count(self):
        dead = [{"pid": 3, "signal": "SIGABRT"}]
        snaps = [snap(0, {1: None, 2: None, 3: None}), snap(1, {1: 2, 2: 3, 3: None}), snap(2, {1: 2, 2: 3, 3: None}),
                 snap(3, {1: None, 2: None, 3: None}), snap(4, {1: None, 2: None}, dead)]
        self.assertEqual([w["pid"] for w in self.investigate(snaps)["links"]], [2, 1])

    def test_silence_does_not_blame_an_idle_wait(self):
        a = self.investigate([snap(0, {1: 2, 2: None}), snap(1, {1: 2, 2: None})])
        self.assertEqual((a["trigger"]["kind"], a["root"], a["links"]), ("silent", None, []))
        self.assertIn("No process had got stuck", facts(a)[-1])
        render(a)

    def test_idle_thread_does_not_hide_the_real_wait(self):
        # p2 has one thread that always waits on p9 by design; its other thread gets stuck on p3 at 5s.
        a = self.investigate((snap(t, {1: 2 if t >= 6 else None, 2: [9, 3 if t >= 5 else None], 3: None, 9: None})
                              for t in range(20)), watch=["p1"])
        self.assertEqual(a["root"], 3)

    def test_empty_source_saves_nothing(self):
        self.assertIsNone(record([], self.path))
        self.assertFalse(self.path.exists())


class QnxTest(Base):
    # The shape of these lines follows real QNX 8.0 output of `pidin -F "%a|%N|%n|%A"`: values padded with a space.
    def test_parse_threads(self):
        text = ["     pid|tid|STATE|Blocked|name", "1|1|READY | |proc/boot/procnto-smp-instr ",
                "4101|1|REPLY |1 |bin/a ", "4102|2|SEND |4101 |bin/b ", "4103|1|MUTEX |4102-01 #1 |bin/c ",
                "4103|2|MUTEX |4103-01 #1 |bin/c ", "4103|3|MUTEX |0x4b2c10 |bin/c ", "4104|1|RECEIVE |1 |bin/d "]
        threads, programs = qnx.parse_threads(text)
        on = {(pid, th["tid"]): th["on"] for pid, ths in threads.items() for th in ths}
        self.assertEqual(on, {(1, 1): None, (4101, 1): None, (4102, 2): 4101, (4103, 1): 4102,
                              (4103, 2): None, (4103, 3): None, (4104, 1): None})
        self.assertEqual(programs[1], "procnto-smp-instr")

    def test_crash_is_found_through_the_core_file(self):
        logger, sensor = "84512|1|RUNNING | |usr/bin/python3 ", "84513|1|REPLY |84512 |usr/bin/python3 "
        free, me = "84513|1|NANOSLEEP | |usr/bin/python3 ", "99999|1|RUNNING | |bin/pidin "

        def sample(threads, cores):
            return ["@threads", "pid|tid|state", *threads, me, "@memory", "/proc/84512/vmstat:as_stats.rss=0x1a7 (1.652MB)",
                    "@cores", "total 9", "-rw-r----- 1 root 30 5 2026-12-10 21:00 old.core", *cores, "@end"]

        lines = ["motd", "@threads", logger, sensor, "@args", "84512|python3 /tmp/logger.py crash ", "84513|python3 /tmp/sensor.py ",
                 "@memory", "@cores", "-rw-r----- 1 root 30 5 2026-12-10 21:00 old.core", "@end", *sample([logger, sensor], []), *sample([free], []),
                 *sample([free], ["-rw-r----- 1 root 30 99 2026-12-10 21:29 python3.84512.core"]), "@threads", logger]  # the last sample is cut off
        clock = iter(i * 0.5 for i in range(99))
        snaps = list(qnx.snapshots(lines, lambda: next(clock)))
        self.assertEqual([(p["name"], p["mem_kb"]) for p in snaps[1]["procs"]], [("logger", 1692), ("sensor", 0)])
        self.assertEqual([len(s["crashed"]) for s in snaps], [0, 0, 0, 1])
        a = self.investigate(snaps)
        self.assertEqual((a["names"][a["root"]], [a["names"][w["pid"]] for w in a["links"]]), ("logger", ["sensor"]))


class FakeIpc:
    """QNX messages replaced by queues, to check the demo's message flow on any PC."""
    servers = {}

    def attach(self, name):
        self.servers[name] = queue.Queue()
        return self.servers[name]

    def open(self, name):
        return self.servers[name]

    def send(self, server):
        done = threading.Event()
        server.put(done)
        return done.wait(0.5)

    def receive(self, server):
        return server.get()

    def reply(self, done):
        done.set()


class QnxDemoTest(unittest.TestCase):
    def test_brake_gets_stuck_behind_the_logger(self):
        ticks = iter([0] * 8 + [11] * 10 ** 4)  # the logger answers a few times, then passes its failure time
        ipc = FakeIpc()
        threading.Thread(target=qnx_demo.logger, args=(ipc, "freeze", lambda: next(ticks)), daemon=True).start()
        while "bb_logger" not in ipc.servers:
            pass
        answered = []
        real_send = ipc.send
        ipc.send = lambda server: answered.append(real_send(server)) or answered[-1]
        log = ipc.open("bb_logger")
        while ipc.send(log):
            pass
        self.assertGreaterEqual(answered.count(True), 2)
        self.assertFalse(answered[-1])


class PcDemoTest(Base):
    def test_real_processes_crash_and_the_chain_is_right(self):
        # The same demo with shorter delays.
        with mock.patch.object(pc.qnx_demo, "logger", fast_logger):
            source = pc.run("crash")
            self.addCleanup(source.close)
            a = self.investigate(source, ["brake_controller"])
        self.assertEqual((a["trigger"]["kind"], a["names"][a["root"]]), ("crash", "logger"))
        self.assertEqual([(a["names"][w["pid"]], a["names"][w["on"]]) for w in a["links"]],
                         [("sensor", "logger"), ("brake_controller", "sensor")])


class ReportTest(Base):
    def test_every_scenario_renders(self):
        for name in sim.SCENARIOS:
            page = render(self.scenario(name)[0], ai="The logger <b>", ai_flags=["99"])
            self.assertIn("<svg", page)
            self.assertIn("Data: <b>", page)
            self.assertIn("The logger &lt;b&gt;", page)

    def test_names_from_the_target_cannot_inject_html(self):
        s = snap(0, {1: None}, [{"pid": 1, "signal": "<script>"}])
        s["procs"][0]["name"] = "<script>alert(1)</script>"
        self.assertNotIn("<script>", render(self.investigate([s])))


class ExplainTest(unittest.TestCase):
    def test_sends_facts_and_returns_text(self):
        got = {}

        class Stub(BaseHTTPRequestHandler):
            def do_POST(self):
                got["path"] = self.path
                got["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices": [{"message": {"content": "the logger did it"}}]}')

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Stub)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.handle_request, daemon=True).start()
        with mock.patch.dict(os.environ, {"BLACKBOX_LLM_URL": f"http://127.0.0.1:{server.server_port}/v1"}):
            self.assertEqual(explain(["logger crashed"]), "the logger did it")
        self.assertEqual(got["path"], "/v1/chat/completions")
        self.assertIn("logger crashed", got["body"]["messages"][1]["content"])

    def test_flags_what_the_facts_do_not_contain(self):
        known = ["At 14.0s, logger crashed (SIGSEGV)."]
        names = ["logger", "media_player"]
        good = "At 14 seconds the logger crashed. Probable cause: the logger crashed. Unknown: why."
        self.assertEqual(problems(good, known, names, "logger"), [])
        bad = " ".join(problems("Probable cause: a deadlock in media_player at 13.2s. Unknown: logger.", known, names, "logger"))
        for expected in ("'13.2'", "'media_player'", "'deadlock'", "does not name logger"):
            self.assertIn(expected, bad)

    def test_flags_a_shortened_chain_and_memory_as_the_cause(self):
        known = ["logger memory grew from 14 MB to 30 MB.", "At 19.2s, sensor started waiting on logger and got no reply.",
                 "At 19.2s, brake_controller started waiting on sensor and got no reply.", "At 23.4s, logger crashed (python3.core)."]
        names = ["logger", "sensor", "brake_controller", "sh"]
        # What qwen2.5-coder:7b really wrote about our first QNX crash.
        real = ("At 19.2s, the logger process experienced a memory growth from 14 MB to 30 MB, which likely caused it to crash at "
                "23.4s. The sensor and brake_controller processes were waiting on the logger at the time of the crash.\n\n"
                "Probable cause: The logger process crashed due to excessive memory usage.\n\nUnknown: why memory grew.")
        self.assertEqual(problems(real, known, names, "logger"), [
            "the recording does not show brake_controller waiting on logger",
            "it blames memory use, but the recording only shows that memory grew"])
        good = ("The logger's memory grew from 14 MB to 30 MB. At 19.2s, sensor started waiting on the logger, and brake_controller "
                "started waiting on sensor. At 23.4s the logger crashed.\nProbable cause: the logger crashed after it stopped "
                "answering.\nUnknown: whether the memory growth caused the crash.")
        self.assertEqual(problems(good, known, names, "logger"), [])
        lock = "At 1.0s, sensor started waiting for a lock held by logger."
        self.assertEqual(problems("sensor waited for logger. Probable cause: logger.", [lock], names, "logger"), [])


if __name__ == "__main__":
    unittest.main()
