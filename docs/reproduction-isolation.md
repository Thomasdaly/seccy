# Reproduction isolation on the 2060

**14 December 2026, Brisbane.** Two clean synthetic trials passed on the
2060. A third guest received one fake environment variable between them.
It refused to run the workload, and the next guest started clean.

This proves separation for the fixed [offline check](../scripts/verify_reproduction_isolation.py)
on the tested host. The CLI still performs its own HTTP work on the M1.
No target credentials, service keys, evidence, lab traffic or human verdicts
were used. The check accepts only the pinned runtime archive. It cannot
execute a supplied reproduction or contact a target.

## What ran

| Component | Observation |
|---|---|
| Host | Ubuntu 26.04.1 on WSL2, Linux 6.18.58.1, x86-64, Python 3.14.4 |
| Runtime | gVisor `runsc` release `20261207.4`, rootless, `ptrace` platform |
| Verifier SHA-256 | `65acd686a1fdca47638348fbb8887e39cb490747b84216afde178fa94879102c` |
| Runtime integrity | The [release archive](https://storage.googleapis.com/gvisor/releases/release/20261207.4/x86_64/gvisor.tar.bz2) matched its [published SHA-512](https://storage.googleapis.com/gvisor/releases/release/20261207.4/x86_64/gvisor.tar.bz2.sha512). The verifier hashes the bytes it extracts. |
| Lifecycle | Three separate OCI bundles. Each trial had a 30-second timeout, a fresh process tree, a private memory-backed scratch directory and a read-only root. |
| Cleanup | The verifier removed its runtime state. An independent host check found zero remaining trial directories or gVisor processes for the account. The temporary download was removed. No daemon was installed. |

The default `systrap` platform reported a memory error. Startup diagnostics
identified a busy seccomp notification resource. No host settings changed.
The [gVisor platform guide](https://gvisor.dev/docs/architecture_guide/platforms/)
lists `ptrace` as unsupported. **Keep this test limited to synthetic data.**
Approval for general reproduction remains open. It needs a supported runtime,
a reviewed input boundary and separate verification of the actual workflow.

## Checks and controls

- **Identity and process access.** The guest saw PID 1 and UID 65534, zero
  effective capabilities and no inherited descriptors above standard I/O.
  Its entire environment was `HOME=/`. The negative control had to exit with
  the exact environment refusal. A generic startup failure would fail the test.
- **Filesystem.** A host-only marker, home directories, the Windows drive
  mount and Docker sockets were absent. A write to a directory with writable
  mode bits returned the read-only filesystem error. Only the copied
  interpreter, its selected dependencies and the fixed check were in the
  guest image. No host directory was mounted into the guest.
- **Network.** The host first connected to its own temporary loopback listener.
  The guest had no non-loopback interfaces, could not reach that listener
  and left no queued connection. The guest had no external network.
- **Freshness.** Each clean trial exclusively created the same temporary
  filename. The file was absent from the backing root and the container ID
  was gone after exit. Both clean trials had to return the exact success
  marker and empty standard error.

## Repeat the synthetic check

Use the same unprivileged Ubuntu host and a private scratch directory. The
script depends on that host's Python 3.14 build and library layout. It uses
the [rootless runtime](https://gvisor.dev/docs/user_guide/rootless/) directly
with an explicit OCI bundle. It does not register a Docker runtime.
Obtain the pinned archive above using the [official release instructions](https://gvisor.dev/docs/user_guide/install/#point-release).
Keep the archive outside the repository. From the repository root, with
`ARCHIVE` set to the local archive path, run the standalone verifier.

```bash
env -i PATH=/usr/bin:/bin HOME=/nonexistent /usr/bin/python3 -I -S \
  scripts/verify_reproduction_isolation.py "$ARCHIVE"
```

The observed result was

```text
PASS gVisor 20261207.4 ptrace | two clean trials | synthetic leak refused | cleanup complete
```

Any other result requires investigation. The [portable tests](../orchestrator/tests/test_reproduction_isolation.py)
check the guest configuration and refusal paths. Passing them alone cannot
establish that a Linux guest ran.

## Offline VM check

A second [standalone verifier](../scripts/verify_reproduction_vm.py) boots a
diskless QEMU guest and runs the same synthetic trials inside gVisor. It takes a
directory containing `deb/` with the Ubuntu packages it names and
`gvisor.tar.bz2` beside it. It installs nothing and downloads nothing. It checks
each package against the local apt metadata and the archive against its pinned
SHA-512. Run it as an ordinary user:

```bash
env -i PATH=/usr/bin:/bin HOME=/nonexistent /usr/bin/python3 -I -S \
  scripts/verify_reproduction_vm.py PACKAGE_DIRECTORY
```

On 16 December 2026, on the 2060 host, guest RAM of 1536 MB passed 4 of 8 boots.
The failures were `Initramfs unpacking failed: write error` in the guest, which
then stopped with `SECCY:fail-copy`. The script now uses 2560 MB and passed 8 of
8 in that comparison and 5 of 5 in a later run. A portable test keeps the RAM
setting at or above 2560 MB. This result proves only the fixed synthetic
workload inside the offline VM. General reproduction isolation remains open.
