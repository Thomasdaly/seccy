"""Run fixed, offline isolation trials on the x86-64 Ubuntu 2060 host.

No target, application code, credential, arbitrary guest command or snapshot
is accepted. Only the checksum-pinned gVisor release archive is an input.
"""

import hashlib
import io
import json
import os
import select
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


RELEASE = "20261207.4"
SHA512 = (
    "acef18193eb7922ce0b3eb04c8b958779a34eec4f198ad00e16774930c80ce9d"
    "dd999fa3e2f34bbe8323c51c9688a98ba063baa835b75e95ec56e7f6302332c9"
)

# The guest has only the interpreter, its startup dependencies and this file.
# Its sole network operation targets a disposable listener on host loopback.
GUEST = r"""
import _socket
import errno
import os
import sys

def require(ok, reason):
    if not ok:
        raise SystemExit(reason)

require(os.geteuid() == 65534 and os.getpid() == 1, "identity")
require(dict(os.environ) == {"HOME": "/"}, "environment")
require(os.uname().nodename == "isolated-check", "hostname")
require(not any(os.path.exists(p) for p in
    (sys.argv[1], "/home", "/root", "/mnt/c", "/run/docker.sock", "/var/run/docker.sock")), "host files")
for fd in map(int, os.listdir("/proc/self/fd")):
    if fd < 3:
        continue
    try:
        os.fstat(fd)
    except OSError as exc:
        require(exc.errno == errno.EBADF, "descriptors")
    else:
        raise SystemExit("descriptors")
with open("/proc/self/status") as status:
    fields = dict(line.split(":", 1) for line in status if ":" in line)
require(int(fields["CapEff"], 16) == 0, "capabilities")
with open("/proc/net/dev") as devices:
    require(all(line.split(":")[0].strip() == "lo" for line in devices if ":" in line), "interfaces")
sock = _socket.socket()
sock.settimeout(2)
code = sock.connect_ex(("127.0.0.1", int(sys.argv[2])))
sock.close()
require(code in (errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH), "listener")
try:
    open("/write-check/probe", "xb").close()
except OSError as exc:
    require(exc.errno == errno.EROFS, "root filesystem")
else:
    raise SystemExit("root filesystem")
with open("/tmp/one-trial-only", "xb") as out:
    out.write(b"synthetic")
print("isolated synthetic trial passed")
"""


def guest_spec(marker, port):
    return {
        "ociVersion": "1.1.0",
        "hostname": "isolated-check",
        "root": {"path": "rootfs", "readonly": True},
        "process": {
            "terminal": False, "cwd": "/", "env": [], "noNewPrivileges": True,
            "user": {"uid": 65534, "gid": 65534},
            "capabilities": {name: [] for name in ("bounding", "effective", "inheritable", "permitted", "ambient")},
            "args": ["/usr/bin/python3", "-I", "-S", "-B", "/check.py", str(marker), str(port)],
        },
        "mounts": [
            {"type": "proc", "source": "proc", "destination": "/proc", "options": ["ro", "nosuid", "nodev", "noexec"]},
            {"type": "tmpfs", "source": "tmpfs", "destination": "/tmp",
             "options": ["nosuid", "nodev", "noexec", "size=1m", "mode=1777"]},
        ],
        "linux": {"namespaces": [{"type": name} for name in ("mount", "network", "pid", "ipc", "uts")]},
    }


def build_root(root):
    root.mkdir(mode=0o755)
    for directory in ("tmp", "proc", "dev"):
        (root / directory).mkdir()
    # A read-only mount must prevent writes even when mode bits allow them.
    (root / "write-check").mkdir()
    (root / "write-check").chmod(0o777)
    (root / "usr/lib/python3.14/lib-dynload").mkdir(parents=True)
    files = [
        "usr/bin/python3", "lib64/ld-linux-x86-64.so.2", "usr/lib/python3.14/os.py",
        *("usr/lib/x86_64-linux-gnu/" + lib for lib in ("libm.so.6", "libz.so.1", "libexpat.so.1", "libc.so.6")),
        *("usr/lib/python3.14/encodings/" + file for file in ("__init__.py", "aliases.py", "utf_8.py", "ascii.py")),
    ]
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(Path("/") / name, path)
    (root / "check.py").write_text(GUEST, encoding="ascii")


def check_result(result, *, negative_control=False):
    if negative_control:
        if (result.returncode, result.stdout, result.stderr) != (1, b"", b"environment\n"):
            raise RuntimeError("synthetic environment leak was not detected as expected")
        return
    if result.returncode or result.stderr or result.stdout != b"isolated synthetic trial passed\n":
        # Never reflect arbitrary process diagnostics into the verification log.
        for label in ("identity", "environment", "hostname", "host files", "descriptors",
                      "capabilities", "interfaces", "listener", "root filesystem"):
            if label.encode() in result.stderr.splitlines():
                raise RuntimeError("guest check failed: " + label)
        raise RuntimeError("isolated trial failed or returned unexpected output")


def trial(runtime, work, *, negative_control):
    state = work / "state"
    state.mkdir()
    marker = work / "host-only"
    marker.write_bytes(os.urandom(32))
    build_root(work / "rootfs")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        # Prove that the endpoint really is reachable on the host.
        with socket.create_connection(listener.getsockname(), timeout=2):
            listener.accept()[0].close()
        spec = guest_spec(marker, listener.getsockname()[1])
        if negative_control:
            spec["process"]["env"].append("SYNTHETIC_CANARY=must-be-refused")
        (work / "config.json").write_text(json.dumps(spec))
        command = [
            "/usr/bin/unshare", "--user", "--map-root-user", "--mount", "--net", "--pid",
            "--fork", "--kill-child", "--mount-proc", str(runtime), "--root=" + str(state),
            "--rootless", "--platform=ptrace", "--network=none", "--ignore-cgroups", "--directfs=false",
            "--host-uds=none", "--host-fifo=none", "run", "isolation-check",
        ]
        result = subprocess.run(command, cwd=work, env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"},
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=30, close_fds=True)
        check_result(result, negative_control=negative_control)
        if select.select([listener], [], [], 0)[0]:
            raise RuntimeError("host listener received an unexpected connection")
    if (state / "isolation-check").exists() or (work / "rootfs/tmp/one-trial-only").exists():
        raise RuntimeError("guest state survived the trial")


def verify(archive):
    with tempfile.TemporaryDirectory(prefix="seccy-isolation-", dir="/tmp") as temp:
        work = Path(temp)
        # Extract exactly the bytes that were checked, even if the file changes.
        with archive.open("rb") as source:
            data = source.read(86 * 1024 * 1024)
        if hashlib.sha512(data).hexdigest() != SHA512:
            raise RuntimeError("gVisor checksum mismatch")
        if sys.platform != "linux" or os.uname().machine != "x86_64" or os.geteuid() == 0:
            raise RuntimeError("requires an unprivileged Linux x86-64 account")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:bz2") as bundle:
            bundle.extractall(work, filter="data")
        for negative_control in (False, True, False):
            with tempfile.TemporaryDirectory(dir=work) as scratch:
                trial(work / "runsc", Path(scratch), negative_control=negative_control)
    if work.exists():
        raise RuntimeError("temporary state was not removed")
    print(f"PASS gVisor {RELEASE} ptrace | two clean trials | synthetic leak refused | cleanup complete")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 -I -S verify_reproduction_isolation.py gvisor.tar.bz2")
    try:
        verify(Path(sys.argv[1]))
    except RuntimeError as error:
        sys.exit(str(error))
    except (OSError, subprocess.TimeoutExpired, tarfile.TarError):
        sys.exit("isolation verification failed during setup, execution or cleanup")
