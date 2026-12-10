"""Start the QNX 8.0 virtual machine in this window. Usage: python vm.py [whpx|tcg]

The QNX console appears here, and QNX answers SSH on this PC only, at port 2222.
Stop it with Ctrl+A, then X.
"""
import shutil
import subprocess
import sys
from pathlib import Path

VM = Path(__file__).resolve().parent / ".vm"
QEMU = VM / "qemu" / "qemu-system-x86_64.exe"


def command(accel="tcg"):
    qemu = str(QEMU) if QEMU.exists() else shutil.which("qemu-system-x86_64")
    if not qemu:
        sys.exit("QEMU not found. See docs/qnx-setup.md.")
    return [
        qemu, "-accel", accel, "-cpu", "max", "-smp", "2", "-m", "1G", "-nographic",
        "-kernel", "output/ifs.bin",
        "-drive", "file=output/disk-qemu.vmdk,format=vmdk,if=ide",
        # 127.0.0.1 only: the image's default passwords are public.
        "-netdev", "user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22",
        "-device", "virtio-net-pci,netdev=net0",
        "-object", "rng-builtin,id=rng0", "-device", "virtio-rng-pci,rng=rng0",
        "-chardev", "stdio,id=con,mux=on,logfile=../console.log",
        "-serial", "chardev:con", "-mon", "chardev=con",
    ]


if __name__ == "__main__":
    sys.exit(subprocess.call(command(*sys.argv[1:2]), cwd=VM / "image"))
