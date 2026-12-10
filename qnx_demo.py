"""A small QNX system that fails on purpose. Run on the target: python3 qnx_demo.py [crash|freeze|deadlock]

brake_controller asks sensor, sensor asks logger, all with real QNX messages. After 10 seconds the logger stops answering
and leaks memory. In "crash" it then aborts; in "freeze" it hangs. In "deadlock" it asks sensor for data while sensor
is still waiting for its answer.
Tested on QNX 8.0 with its own python3. blackbox/pc.py runs the same three roles on a PC.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

FAIL_AFTER = 10.0
CRASH_AFTER = 12.0  # writing the core file takes a few more seconds on an emulated QNX


class NameAttach(ctypes.Structure):
    _fields_ = [("dpp", ctypes.c_void_p), ("chid", ctypes.c_int), ("mntid", ctypes.c_int), ("zero", ctypes.c_int * 2)]


class QnxIpc:
    """The five QNX message calls the demo needs."""

    def __init__(self):
        c = self.c = ctypes.CDLL(None, use_errno=True)
        c.name_attach.restype = ctypes.POINTER(NameAttach)
        c.name_attach.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint]
        c.name_open.argtypes = [ctypes.c_char_p, ctypes.c_int]
        c.MsgSend.restype = ctypes.c_long
        c.MsgSend.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t]
        # 64-bit also carries the value correctly if this QNX version declares rcvid_t as int.
        c.MsgReceive.restype = ctypes.c_int64
        c.MsgReceive.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
        c.MsgReply.argtypes = [ctypes.c_int64, ctypes.c_long, ctypes.c_char_p, ctypes.c_size_t]

    def attach(self, name):
        handle = self.c.name_attach(None, name.encode(), 0)
        if not handle:
            raise OSError(ctypes.get_errno(), "name_attach failed (are you root?)")
        return handle.contents.chid

    def open(self, name):
        while True:  # the server may still be starting
            coid = self.c.name_open(name.encode(), 0)
            if coid != -1:
                return coid
            time.sleep(0.2)

    def send(self, coid):
        reply = ctypes.create_string_buffer(64)
        return self.c.MsgSend(coid, b"data", 4, reply, 64) != -1

    def receive(self, chid):
        """Return the id to reply to, or None for a pulse or a system message that the demo can ignore."""
        msg = ctypes.create_string_buffer(256)
        rcvid = self.c.MsgReceive(chid, msg, 256, None)
        if rcvid in (-1, 0xFFFFFFFF):
            raise OSError(ctypes.get_errno(), "MsgReceive failed")
        if rcvid == 0:
            return None
        if msg.raw[:4] != b"data":  # name_open sends a connect message that only needs an OK
            self.reply(rcvid)
            return None
        return rcvid

    def reply(self, rcvid):
        self.c.MsgReply(rcvid, 0, b"ok", 2)


def logger(ipc, mode, clock=time.monotonic):
    chid, start, leak = ipc.attach("bb_logger"), clock(), []
    while clock() - start < FAIL_AFTER:
        rcvid = ipc.receive(chid)
        if rcvid is not None and clock() - start < FAIL_AFTER:
            ipc.reply(rcvid)
    if mode == "deadlock":
        ipc.send(ipc.open("bb_sensor"))  # never returns
    while mode == "freeze" or clock() - start < CRASH_AFTER:
        if len(leak) < 60:
            leak.append(bytearray(b"x" * 1024 * 1024))  # filled, so the pages are really used
        time.sleep(0.1)
    os.abort()  # dies with SIGABRT, so QNX's dumper writes a core file


def sensor(ipc):
    chid, log = ipc.attach("bb_sensor"), ipc.open("bb_logger")
    while True:
        rcvid = ipc.receive(chid)
        if rcvid is not None:
            ipc.send(log)
            ipc.reply(rcvid)


def brake(ipc, pause=0.5):
    coid = ipc.open("bb_sensor")
    while ipc.send(coid):
        time.sleep(pause)


def main():
    role, mode = Path(sys.argv[0]).stem, sys.argv[1] if len(sys.argv) > 1 else "crash"
    if mode not in ("crash", "freeze", "deadlock"):
        sys.exit(__doc__)
    if role == "logger":
        logger(QnxIpc(), mode)
    elif role == "sensor":
        sensor(QnxIpc())
    elif role == "brake_controller":
        brake(QnxIpc())
    else:
        # Each process runs its own copy, so it shows up in pidin under its own name.
        copies = [Path(__file__).with_name(r + ".py") for r in ("logger", "sensor", "brake_controller")]
        for c in copies:
            shutil.copy(__file__, c)
        children = [subprocess.Popen([sys.executable, str(c), mode]) for c in copies]
        try:
            children[0].wait()
            time.sleep(5)
        finally:
            for c in children:
                c.terminate()


if __name__ == "__main__":
    main()
