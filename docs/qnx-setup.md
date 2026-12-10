# Setting up QNX 8.0 on a Windows PC

Black Box needs one QNX 8.0 machine to watch. This sets up a virtual one with QEMU.

Tested on Windows 11 with QNX SDP 8.0, QNX Software Center 2.0.4, QEMU 11.1.0 and Python 3.13.

## Part 1: needs your own account

1. **Licence.** Open <https://qnx.com/getqnx>, create a myQNX account, accept the free non-commercial licence, and
   deploy it to yourself in the myQNX License Manager.
2. **QNX Software Center.** Download the Windows version from the same site, install it and sign in once.
3. **QNX SDP 8.0.** Install it in the Software Center, or use its command line, which reuses the sign-in (5 GB):

   ```
   cd "C:\QNX\QNX Software Center"
   qnxsoftwarecenter_clt -syncLicenseKeys -activateAll
   qnxsoftwarecenter_clt -mirrorBaseline qnx800 -installBaseline com.qnx.qnx800 -destination %USERPROFILE%\qnx800
   ```

4. **QEMU for Windows.** Install it from <https://www.qemu.org/download/#windows> and add its folder to `PATH`.

## Part 2: the virtual machine

In a `cmd` window, in the project folder:

```
mkdir .vm\image
ssh-keygen -t ed25519 -N "" -f .vm/id_qnx
cd .vm\image
%USERPROFILE%\qnx800\qnxsdp-env.bat
mkqnximage --noprompt --type=qemu --arch=x86_64 --python=yes --cpu=2 --ram=1G --data-size=200 --hostname=blackbox --ssh-ident=../id_qnx.pub --build
cd ..\..
python vm.py
```

The QNX console opens in that window, and `Startup complete` appears within a minute. Stop it with Ctrl+A, then X.
Only this PC can reach the machine, through port 2222. Keep it that way: its default passwords are public.

In a second window, copy the demo over and check that Python works:

```
scp -i .vm/id_qnx -P 2222 qnx_demo.py root@127.0.0.1:/tmp/
ssh -i .vm/id_qnx -p 2222 root@127.0.0.1 python3 --version
```

`dumper`, which writes the core files, is already running with its folder at `/data/var/dumper`.

## If something fails

- **`No module named 'encodings'` on QNX.** `mkqnximage` could not compile Python's library, because the first
  `python3.13` on the PC's `PATH` does not work. Fix that, delete `.vm/image/output/option_files/opt_python_pyc`, and
  build again.
- **`No system clock` at start-up.** QEMU's Windows acceleration (`whpx`) did this on our PC, so `vm.py` uses plain
  emulation. That is slower: Black Box gets about 1 sample per second instead of 2.
