"""Create, manually prepare and cold-boot a disposable offline Windows x64 lab."""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[3]
MARKER = ".nova-win11-v1"
DISK = "windows.qcow2"
ACCELS = ("auto", "tcg", "icount", "kvm", "hvf")
CHUNK = 4 * 1024 * 1024
CHUNK_HASH = "sha256-4m-v1:"


def require(test, message):
    if not test:
        raise ValueError(message)


def physical(path):
    require(
        path.is_absolute()
        and ".." not in path.parts
        and path.resolve() == path
        and "," not in str(path)
        and str(path).isprintable(),
        f"Use an absolute physical path without commas, links or parent traversal: {path}",
    )


def private(path):
    info = path.lstat()
    require(
        stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
        f"Expected an owned private directory (0700): {path}",
    )


def regular(path, *, source=False):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode), f"Expected a regular file: {path}")
    if source:
        physical(path)
        require(info.st_size, f"Empty input: {path}")
    else:
        require(info.st_uid == os.getuid() and info.st_nlink == 1, f"Unsafe lab file: {path}")


def location(path):
    physical(path)
    require(not path.is_relative_to(CHECKOUT), "Keep all VM data outside the checkout")
    private(path.parent)


def binary(name):
    found = shutil.which(name)
    require(found and os.path.isabs(found), f"Add {name} to PATH using its absolute directory")
    return found


def image(directory, *args):
    subprocess.run([binary("qemu-img"), "create", "-f", "qcow2", *args], cwd=directory, check=True)


@contextmanager
def open_regular(path, writable=False):
    flags = os.O_RDWR if writable else os.O_RDONLY
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r+" if writable else "rb") as stream:
        info = os.fstat(fd)
        require(
            stat.S_ISREG(info.st_mode) and identity(info) == identity(path.lstat()),
            f"File changed while opening: {path}",
        )
        yield stream


def copy(source, target):
    with open_regular(source) as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst)


def initialize(base, code, template):
    regular(code, source=True)
    regular(template, source=True)
    require(not code.samefile(template), "Use distinct UEFI code and variable store files")
    base.mkdir(mode=0o700)
    (base / "tpm").mkdir(mode=0o700)
    copy(code, base / "code.fd")
    copy(template, base / "vars.fd")
    image(base, DISK, "96G")
    with (base / MARKER).open("x") as marker:
        marker.write("new")


def files(base, installed):
    private(base / "tpm")
    paths = [base / DISK, base / "code.fd", base / "vars.fd", *sorted((base / "tpm").iterdir())]
    for path in paths:
        regular(path)
    for path in paths[:3]:
        require(path.stat().st_size, f"Empty boot file: {path}")
    if installed:
        require((base / "tpm/tpm2-00.permall").stat().st_size, "Missing persistent TPM state")
    return paths


def identity(info):
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_uid,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def snapshot(base, paths):
    # Catch replacements, changed permissions and directory entry changes too.
    return {p: identity(p.lstat()) for p in [base, base / MARKER, base / "tpm", *paths]}


def disk_digest(stream):
    # Hash the ordered sequence of fixed-width digests. The reader is sequential,
    # with at most four outstanding 4 MiB chunks regardless of disk size.
    root = hashlib.sha256()
    pending = deque()
    workers = min(4, os.cpu_count() or 1)
    with ThreadPoolExecutor(workers) as pool:
        while block := stream.read(CHUNK):
            pending.append(pool.submit(hashlib.sha256, block))
            if len(pending) == workers:
                root.update(pending.popleft().result().digest())
        for future in pending:
            root.update(future.result().digest())
    return CHUNK_HASH + root.hexdigest()


def fingerprint(base, paths, chunked=True):
    # Pre-existing seals use SHA-256 over the entire byte stream.
    hashes = {}
    for path in paths:
        before = path.lstat()
        require(not before.st_mode & 0o222, f"Sealed file is writable: {path}")
        name = str(path.relative_to(base))
        with open_regular(path) as stream:
            fd = stream.fileno()
            require(identity(before) == identity(os.fstat(fd)), "Sealed base changed while opening")
            if chunked and name == DISK:
                hashes[name] = disk_digest(stream)
            else:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
            require(
                identity(before) == identity(os.fstat(fd)) == identity(path.lstat()),
                "Sealed base changed while hashing",
            )
    return json.dumps(hashes, sort_keys=True)


def kvm_available():
    try:
        fd = os.open("/dev/kvm", os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            # KVM_GET_API_VERSION on Linux x86_64
            return stat.S_ISCHR(os.fstat(fd).st_mode) and fcntl.ioctl(fd, 0xAE00) == 12
        finally:
            os.close(fd)
    except OSError:
        return False


def probe(*command):
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=5)
        return result.stdout.splitlines()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return []


def acceleration(request, executable):
    require(request in ACCELS, "Unknown acceleration profile")
    if request in ("tcg", "icount"):
        return request
    host = os.uname()
    candidate = None
    if host.machine == "x86_64":
        if host.sysname == "Linux" and request in ("auto", "kvm") and kvm_available():
            candidate = "kvm"
        elif host.sysname == "Darwin" and request == "hvf":
            # A translated x86_64 Python process alone does not prove Intel hardware.
            cpu = probe("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string", "kern.hv_support")
            if len(cpu) == 2 and cpu[0].startswith("Intel") and cpu[1] == "1":
                candidate = "hvf"
    if candidate and candidate in probe(executable, "-accel", "help"):
        return candidate
    require(request == "auto", f"Cannot verify {request} support on this host and QEMU build")
    return "tcg"


# fmt: off
def qemu(setup, iso=None, accel="auto"):
    require(setup or iso is None, "Installation media is only allowed during setup")
    executable = binary("qemu-system-x86_64")
    profile = acceleration(accel, executable)
    backend = "tcg,thread=single" if profile == "icount" else profile
    cpu = "host" if profile in ("kvm", "hvf") else "max"
    args = [
        executable, "-name", "Nova-Win11-Eval", "-uuid", str(uuid.uuid4()),
        "-no-user-config", "-nodefaults", "-nic", "none", "-monitor", "none",
        "-machine", "q35,smm=on", "-accel", backend,
        "-global", "driver=cfi.pflash01,property=secure,value=on",
        "-cpu", cpu, "-smp", "4,sockets=1,cores=4,threads=1", "-m", "5632M",
        "-drive", "if=pflash,unit=0,format=raw,readonly=on,file=code.fd",
        "-drive", "if=pflash,unit=1,format=raw,file=vars.fd", "-boot", "menu=on,strict=on",
        "-chardev", "socket,id=chrtpm,path=tpm.sock",
        "-tpmdev", "emulator,id=tpm0,chardev=chrtpm", "-device", "tpm-crb,tpmdev=tpm0",
        "-device", "qemu-xhci,id=usb", "-device", "usb-tablet", "-device", "usb-kbd",
        "-device", "VGA,xres=1280,yres=800,edid=on",
        "-drive", f"file={DISK},format=qcow2,id=os,if=none,cache=writeback,discard=unmap",
        "-device", "ide-hd,drive=os,bus=ide.0,bootindex=1",
    ]
    if profile == "icount":
        args += ["-icount", "shift=0,align=off,sleep=on", "-rtc", "clock=vm"]
    print(f"QEMU profile: {profile} (requested {accel})", flush=True)
    # Preserve D:, E: and F: even with the installation media removed.
    for slot, name in enumerate(("installer", "spare", "kit"), 1):
        drive = f"media=cdrom,id={name},if=none,readonly=on"
        device = f"ide-cd,id={name}dev,drive={name},bus=ide.{slot}"
        if slot == 1 and iso is not None:
            regular(iso, source=True)
            require(iso.suffix.lower() == ".iso", "Expected a Windows installation ISO")
            drive += f",format=raw,file={iso}"
            device += ",bootindex=2"
        args += ["-drive", drive, "-device", device]
    if setup:
        args += [
            "-display", "none", "-vnc", "unix:setup.sock",
            "-audiodev", "none,id=aud", "-chardev", "null,id=out",
        ]
    else:
        args += [
            "-display", "dbus,p2p=on,audiodev=aud",
            "-audiodev", "dbus,id=aud,in.frequency=48000,out.frequency=48000",
            "-qmp", "unix:qmp.sock,server=on,wait=off",
            "-qmp", "unix:vm.sock,server=on,wait=off", "-pidfile", "win.pid",
            "-chardev", "file,id=out,path=guest.log,append=on",
        ]
    return args + ["-device", "intel-hda", "-device", "hda-duplex,audiodev=aud",
                   "-device", "isa-serial,chardev=out"]


# fmt: on
@contextmanager
def child(args, directory):
    proc = subprocess.Popen(args, cwd=directory, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def launch(directory, args, preflight=None):
    tpm = [
        binary("swtpm"),
        "socket",
        "--tpmstate",
        "dir=tpm",
        "--ctrl",
        "type=unixio,path=tpm.sock",
        "--tpm2",
        "--terminate",
    ]
    with child(tpm, directory) as emulator:
        deadline = time.monotonic() + 15
        while not (directory / "tpm.sock").is_socket():
            require(emulator.poll() is None and time.monotonic() < deadline, "TPM did not start")
            time.sleep(0.05)
        if preflight is not None:
            preflight()
        with child(args, directory) as vm:
            require(vm.wait() == 0, "QEMU failed")
        require(emulator.wait(timeout=15) == 0, "TPM shutdown failed")


def write_state(marker, state):
    marker.seek(0)
    marker.truncate()
    marker.write(state)
    marker.flush()
    os.fsync(marker.fileno())


def execute(args):
    base = args.base
    location(base)
    if args.command == "init":
        return initialize(base, args.code, args.vars)
    private(base)
    regular(base / MARKER)
    with open_regular(base / MARKER, writable=True) as marker:
        lock = fcntl.LOCK_SH if args.command == "run" else fcntl.LOCK_EX
        fcntl.flock(marker, lock | fcntl.LOCK_NB)
        marker_id = identity(os.fstat(marker.fileno()))
        require(marker_id == identity((base / MARKER).lstat()), "Base marker changed")
        state = marker.read()
        if args.command == "setup":
            require(state in {"new", "prepared"}, "Interrupted setup or sealed base")
            require(state == "prepared" or args.iso, "Initial setup requires --iso")
            setup_paths = files(base, False)[:3]
            if args.iso:
                setup_paths.append(args.iso)
            originals = {path: identity(path.lstat()) for path in setup_paths}

            def check_setup():
                physical(base)
                private(base)
                for path, original in originals.items():
                    regular(path, source=path == args.iso)
                    require(identity(path.lstat()) == original, "Setup file changed")

            sockets = [base / "setup.sock", base / "tpm.sock"]
            require(not any(os.path.lexists(p) for p in sockets), "Unexpected socket path")
            args_vm = qemu(True, args.iso, getattr(args, "accel", "auto"))
            write_state(marker, "booting")
            print(f"Connect a local VNC client to {sockets[0]}", flush=True)
            launch(base, args_vm, preflight=check_setup)
            for path in sockets:
                if path.is_socket() and not path.is_symlink():
                    path.unlink()
            write_state(marker, "prepared")
        elif args.command == "seal":
            require(state == "prepared", "Complete manual setup and shut down Windows before sealing")
            paths = files(base, True)
            for path in paths:
                with open_regular(path) as stream:
                    regular(path)
                    os.fchmod(stream.fileno(), 0o400)
            before = snapshot(base, paths)
            digest = fingerprint(base, paths)
            require(before == snapshot(base, files(base, True)), "Base changed while sealing")
            write_state(marker, digest)
        else:
            require(state.startswith("{"), "Seal a fully shut down base first")
            run = args.run
            location(run)
            require(not run.is_relative_to(base), "Run outside the base")
            require(not os.path.lexists(run), "Each run needs a new directory")
            paths = files(base, True)
            before = snapshot(base, paths)
            expected = json.loads(state)
            require(isinstance(expected, dict) and isinstance(expected.get(DISK), str), "Invalid seal")
            args_vm = qemu(False, accel=getattr(args, "accel", "auto"))
            chunked = expected[DISK].startswith(CHUNK_HASH)
            require(state == fingerprint(base, paths, chunked), "Sealed base changed")

            def check_base():
                physical(base)
                require(
                    marker_id == before[base / MARKER] and before == snapshot(base, files(base, True)),
                    "Sealed base changed during startup",
                )

            check_base()
            run.mkdir(mode=0o700)
            (run / "tpm").mkdir(mode=0o700)
            identities = {}
            for path in paths:
                if path != base / DISK:
                    name = str(path.relative_to(base))
                    target = run / name
                    copy(path, target)
                    with open_regular(target) as src:
                        identities[target] = identity(os.fstat(src.fileno()))
                        require(
                            hashlib.file_digest(src, "sha256").hexdigest() == expected[name],
                            "Incorrect copy of sealed state",
                        )
            check_base()
            image(run, "-F", "qcow2", "-b", str(base / DISK), DISK)
            identities[run / DISK] = identity((run / DISK).lstat())

            def preflight(before_tpm=False):
                check_base()
                physical(run)
                private(run)
                # swtpm owns and may update the private TPM copies once started.
                current = files(run, True)
                if before_tpm:
                    require(set(current) == set(identities), "Unexpected run state")
                for path in current:
                    if before_tpm or path.parent == run:
                        require(identity(path.lstat()) == identities[path], "Run disk or firmware changed")

            preflight(before_tpm=True)
            launch(run, args_vm, preflight=preflight)


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "setup", "seal", "run"):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument("--base", required=True, type=Path)
        if name in ("setup", "run"):
            command.add_argument(
                "--accel", choices=ACCELS, default="auto", help="auto probes Linux x64 KVM, otherwise uses TCG"
            )
        if name == "init":
            command.add_argument("--code", required=True, type=Path)
            command.add_argument("--vars", required=True, type=Path)
        elif name == "setup":
            command.add_argument("--iso", type=Path)
        elif name == "run":
            command.add_argument("--run", required=True, type=Path)
    return parser.parse_args(argv)


def interrupted(signum, frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    try:
        execute(parse())
    except KeyboardInterrupt:
        sys.exit("Interrupted. Discard incomplete VM state.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Lab refused: {exc}")
