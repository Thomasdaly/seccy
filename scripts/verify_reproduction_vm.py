"""Check one fixed synthetic workload in gVisor inside a diskless offline VM.

Run as an ordinary user on the Ubuntu 2060. Only authenticated Ubuntu packages
and the pinned gVisor tarball are inputs. No target, command or evidence input.
"""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

KERNEL = "7.0.0-48-generic"
GUEST_SHA512 = (
    "acef18193eb7922ce0b3eb04c8b958779a34eec4f198ad00e16774930c80ce9d"
    "dd999fa3e2f34bbe8323c51c9688a98ba063baa835b75e95ec56e7f6302332c9"
)
PACKAGES = (
    "qemu-system-x86 qemu-system-data seabios busybox-static linux-image-" + KERNEL +
    " libjpeg-turbo8 libpmem1 libfdt1 libnuma1 librdmacm1t64 libibverbs1 libslirp0"
    " libaio1t64 liburing2 libndctl6 libdaxctl1 libnl-route-3-200 libnl-3-200"
).split()
ENV = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C"}

# PID 1 of the VM. Nothing in the guest requires host shares or a network.
INIT = r"""#!/bin/busybox sh
export PATH=/bin
/bin/busybox --install -s /bin
stop() { echo "SECCY:fail-$1"; poweroff -f; exit 1; }
mount -t proc proc /proc || stop proc
mount -t sysfs sysfs /sys || stop sys
mount -t devtmpfs devtmpfs /dev || stop dev
mkdir -p /dev/pts /dev/shm /var/run /run /tmp /state
mount -t devpts devpts /dev/pts || stop pts
mount -t tmpfs tmpfs /tmp || stop tmp
[ "$(ls /sys/class/net)" = lo ] || stop interfaces
[ -z "$(ls /sys/block | grep -vE '^(loop|ram)[0-9]+$')" ] || stop disks
[ ! -e /host-only ] && [ ! -e /home ] && [ ! -e /var/run/docker.sock ] || stop host
echo "SECCY:offline"
touch /vm-only
cd /bundle || stop bundle
chmod 777 rootfs/write-check
for kind in clean refused clean; do
    cp "/$kind.json" config.json || stop copy
    env -i PATH=/bin /runsc --root=/state --platform=systrap --network=none \
        --directfs=false --host-uds=none --host-fifo=none --ignore-cgroups \
        run isolation > /tmp/out 2>/tmp/error
    result=$?
    if [ "$kind" = refused ]; then
        [ "$result" = 42 ] && [ "$(cat /tmp/out)" = "variable refused" ] || stop control
    else
        [ "$result" = 0 ] && [ "$(cat /tmp/out)" = "clean guest" ] || stop trial
    fi
    [ ! -e /state/isolation ] && [ ! -e rootfs/tmp/fresh ] || stop state
    echo "SECCY:$kind"
done
echo "SECCY:shutdown"
poweroff -f
"""

# The inner guest has only BusyBox, this non-interactive script and the
# synthetic variable in the negative control. There is no shell input.
CHECK = r"""
set -eu
bb=/bin/busybox
[ "$$" = 1 ] && [ "$($bb id -u)" = 65534 ] || exit 10
[ "$($bb awk '/^CapEff:/ {print $2}' /proc/1/status)" = 0000000000000000 ] || exit 11
for path in /host-only /vm-only /runsc /home /mnt/c /run/docker.sock /var/run/docker.sock; do
    [ ! -e "$path" ] || exit 12
done
if [ "${SYNTHETIC_CANARY:-}" = refuse ]; then echo 'variable refused'; exit 42; fi
[ "$($bb tr '\000' '\n' < /proc/1/environ)" = "HOME=/" ] || exit 13
[ "$($bb hostname)" = "isolated-trial" ] || exit 14
$bb awk -F: '/:/ && $1 !~ /^[ ]*lo$/ {exit 1}' /proc/net/dev || exit 15
if $bb touch /write-check/probe 2>/dev/null; then exit 16; fi
[ ! -e /tmp/fresh ] || exit 17
echo synthetic >/tmp/fresh
[ "$($bb cat /tmp/fresh)" = synthetic ] || exit 18
echo 'clean guest'
"""


def guest_spec(negative):
    return {
        "ociVersion": "1.1.0", "hostname": "isolated-trial",
        "root": {"path": "rootfs", "readonly": True},
        "process": {
            "cwd": "/", "user": {"uid": 65534, "gid": 65534}, "noNewPrivileges": True,
            "args": ["/bin/busybox", "sh", "/check"],
            "env": ["SYNTHETIC_CANARY=refuse"] if negative else [],
            "capabilities": {k: [] for k in ("bounding", "effective", "inheritable", "permitted", "ambient")},
        },
        "mounts": [
            {"destination": "/proc", "type": "proc", "source": "proc", "options": ["ro", "nosuid", "nodev", "noexec"]},
            {"destination": "/tmp", "type": "tmpfs", "source": "tmpfs",
             "options": ["mode=1777", "size=1m", "noexec", "nodev", "nosuid"]},
        ],
        "linux": {"namespaces": [{"type": k} for k in ("pid", "mount", "network", "uts", "ipc")]},
    }


def entry(stream, ino, name, mode, data=b"", device=(0, 0)):
    """Write a single newc entry with independent header and data padding."""
    path = name.encode("ascii") + b"\0"
    fields = (ino, mode, 0, 0, 1, 0, len(data), 0, 0, *device, len(path), 0)
    stream.write(b"070701" + "".join(f"{v:08x}" for v in fields).encode() + path)
    stream.write(b"\0" * (-stream.tell() % 4))
    stream.write(data)
    stream.write(b"\0" * (-stream.tell() % 4))


def initrd(stream, runtime, busybox):
    directories = ("dev proc sys bin tmp run gvisor-bin bundle bundle/rootfs bundle/rootfs/bin "
                   "bundle/rootfs/proc bundle/rootfs/tmp bundle/rootfs/dev bundle/rootfs/write-check")
    for i, path in enumerate(directories.split(), 1):
        entry(stream, i, path, 0o040755)
    entry(stream, 20, "dev/console", 0o020600, device=(5, 1))
    entry(stream, 21, "dev/null", 0o020666, device=(1, 3))
    entry(stream, 22, "init", 0o100755, INIT.encode())
    entry(stream, 23, "bin/busybox", 0o100755, busybox)
    entry(stream, 24, "bundle/rootfs/bin/busybox", 0o100755, busybox)
    entry(stream, 25, "bundle/rootfs/check", 0o100444, CHECK.encode())
    entry(stream, 26, "clean.json", 0o100444, json.dumps(guest_spec(False)).encode())
    entry(stream, 27, "refused.json", 0o100444, json.dumps(guest_spec(True)).encode())
    with runtime.open("rb") as source:
        data = source.read(90_000_000)
    if hashlib.sha512(data).hexdigest() != GUEST_SHA512:
        raise RuntimeError("gVisor checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:bz2") as package:
        for i, member in enumerate(package, 30):
            if member.isfile() and (member.name == "runsc" or member.name.startswith("gvisor-bin/")):
                entry(stream, i, member.name, 0o100755, package.extractfile(member).read())
    entry(stream, 99, "TRAILER!!!", 0)


def extract_packages(source, work):
    # No install, package scripts, downloads, sudo or host configuration.
    for name in PACKAGES:
        candidates = list(source.glob(name + "_*.deb"))
        if len(candidates) != 1:
            raise RuntimeError("missing or ambiguous Ubuntu package")
        with candidates[0].open("rb") as handle:
            data = handle.read(64 * 1024 * 1024)
        meta = subprocess.check_output(["/usr/bin/apt-cache", "show", name], env=ENV, timeout=15)
        hashes = re.findall(rb"^SHA256: ([0-9a-f]{64})$", meta, re.MULTILINE)
        if hashlib.sha256(data).hexdigest().encode() not in hashes:
            raise RuntimeError("Ubuntu package checksum mismatch")
        with tempfile.NamedTemporaryFile(dir=work, suffix=".deb") as package:
            package.write(data)
            package.flush()
            subprocess.run(["/usr/bin/dpkg-deb", "--extract", package.name, work],
                           check=True, env=ENV, timeout=30, capture_output=True)


def vm_command(work):
    emulator = work / "usr/bin/qemu-system-x86_64"
    library_path = work / "usr/lib/x86_64-linux-gnu"
    deps = subprocess.check_output(["/usr/bin/ldd", emulator], text=True, timeout=15,
                                   env={**ENV, "LD_LIBRARY_PATH": str(library_path)})
    if "not found" in deps:
        raise RuntimeError("incomplete emulator dependencies")
    # Bind the emulator, shared objects and boot assets individually. No
    # user directory, system configuration or package cache is exposed.
    args = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session",
            "--cap-drop", "ALL", "--clearenv", "--setenv", "LD_LIBRARY_PATH", "/deps",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for name, path in re.findall(r"^\s*(\S+) => (/\S+) ", deps, re.MULTILINE):
        args.extend(["--ro-bind", path, "/deps/" + name])
    loader = "/lib64/ld-linux-x86-64.so.2"
    return args + [
        "--ro-bind", loader, loader, "--ro-bind", str(emulator), "/qemu",
        "--ro-bind", str(work / "usr/share/seabios/bios-256k.bin"), "/bios",
        "--ro-bind", str(work / "usr/share/qemu/linuxboot_dma.bin"), "/rom/linuxboot_dma.bin",
        "--ro-bind", str(work / "boot" / ("vmlinuz-" + KERNEL)), "/kernel",
        "--ro-bind", str(work / "trial.cpio"), "/initrd", "--remount-ro", "/",
        "--", "/qemu", "-machine", "pc,accel=tcg", "-cpu", "max", "-m", "2560M", "-smp", "1",
        "-nodefaults", "-no-user-config", "-nic", "none", "-display", "none", "-monitor", "none",
        "-serial", "stdio", "-no-reboot", "-L", "/rom", "-bios", "/bios",
        "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
        "-kernel", "/kernel", "-initrd", "/initrd", "-append", "console=ttyS0 quiet panic=1 rdinit=/init",
    ]


def check_boot(result):
    events = [line for line in result.stdout.splitlines() if line.startswith(b"SECCY:")]
    expected = [b"SECCY:offline", b"SECCY:clean", b"SECCY:refused", b"SECCY:clean", b"SECCY:shutdown"]
    if result.returncode or events != expected:
        raise RuntimeError("VM did not prove the expected sequence and clean shutdown")


def verify(source):
    if sys.platform != "linux" or os.uname().machine != "x86_64" or os.geteuid() == 0:
        raise RuntimeError("requires an unprivileged Linux x86-64 account")
    with tempfile.TemporaryDirectory(prefix="seccy-guest-", dir="/tmp") as scratch:
        work = Path(scratch)
        extract_packages(source / "deb", work)
        with (work / "trial.cpio").open("xb") as stream:
            initrd(stream, source / "gvisor.tar.bz2", (work / "usr/bin/busybox").read_bytes())
        (work / "host-only").touch()
        result = subprocess.run(vm_command(work), cwd=work, env=ENV, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=180, close_fds=True)
        check_boot(result)
    if work.exists():
        raise RuntimeError("temporary VM state was not removed")
    print("PASS offline Linux VM | gVisor systrap | clean, refused, clean | shutdown and cleanup")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: verify_reproduction_vm.py PACKAGE_DIRECTORY")
    try:
        verify(Path(sys.argv[1]))
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (OSError, subprocess.SubprocessError, tarfile.TarError):
        sys.exit("VM preparation, launch, timeout or cleanup failure")
