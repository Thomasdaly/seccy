# Seccy stack and readiness guide

**Current scope · 14 December 2026.** The runner supports the private VAmPI
lab twins. The dashboard also recognises crAPI records. Neither the lab nor
the synthetic demo establishes permission to test an external system.

Start with the [first-run checklist](#9-first-run-checklist). The
[architecture diagram](harness-architecture.svg) and its
[editable source](harness-architecture.drawio) distinguish proposed components
from deployed services. The [project overview](../README.md#progress) records
the revision checked.

## 1. Design principles

1. **Keep decisions auditable.** A deterministic lab signal can enter the review queue. A named reviewer decides the verdict.
2. **Account for model use by route.** Separate local calls, hosted reasoning and judge spend. Route configuration alone says nothing about which calls a run made.
3. **Require evidence.** A nonblank reference is a database prerequisite for confirmation. A reviewer must still verify the evidence, the claimed impact and the limits of the observation.
4. **Separate credentials from untrusted work.** The response decoder has a narrow sandbox. Isolating an entire reproduction requires a separate boundary.
5. **Measure cost and coverage.** Preserve missing telemetry as unknown and distinguish run costs from the cost of an accepted report.

## 2. Hardware roles

| Machine | Current responsibility | Boundary |
|---|---|---|
| M1, macOS | Python 3.13 runner, private artifacts, offline tests | The runner performs HTTP I/O. A separate local process decodes a single response. |
| RTX 2060, WSL2 | Docker services, Ollama and the optional private lab | The lab has separate configuration. A temporary gVisor guest passed a [synthetic isolation check](reproduction-isolation.md). No permanent runtime was installed. |

## 3. The stack

| Component | Current implementation |
|---|---|
| [Orchestrator](../orchestrator/README.md) | Python lab runner with a vendored spec, deterministic signal evaluation and a human review queue |
| [Database](../db/harness.sql) | PostgreSQL stores run metadata, evidence references, verdicts and shared stop policy. Reviewer and runner permissions are separate. |
| [Dashboard](../dashboard/README.md) | FastAPI and local static assets. The dashboard reads upstream data and writes its own health history to a dedicated SQLite volume. |
| [Services](../docker-compose.yml) | LiteLLM, Qdrant, PostgreSQL, Langfuse and its worker, ClickHouse, Redis, MinIO and the dashboard |
| [Review archive](../orchestrator/README.md#cross-run-review-archive) | Optional Qdrant archive using derived identifiers. A reviewer links related records across runs. |
| [Lab](../lab/README.md) | VAmPI twins and optional crAPI fixtures. The dashboard and runner use different scoring rules. |

## 4. High-level install

### 4.0 Mesh (all machines)
Install Tailscale on each, then `tailscale up` — per OS:
- **M1 (macOS):** `brew install --cask tailscale` (or the App Store app)
- **RTX 2060:** inside WSL2 with `curl -fsSL https://tailscale.com/install.sh | sh` (or the Tailscale Windows installer on the host + WSL2 mirrored networking)

### 4.1 RTX 2060 box (Windows + WSL2) — services and optional lab

Run everything from a WSL2 Linux shell; the Windows host only supplies the GPU driver.

```powershell
# elevated PowerShell on Windows (once)
wsl --install -d Ubuntu          # WSL2 + Ubuntu; reboot if asked
```
Install NVIDIA's **"CUDA on WSL"** driver on the Windows host (the standard Game Ready / Studio driver includes it) so the 2060 appears inside WSL2. Do **not** install a Linux NVIDIA driver in the distro — the GPU comes from the host driver.

Everything else runs in the **Ubuntu (WSL2) shell**:
```bash
# enable systemd so Docker and Tailscale run as services
printf '[boot]\nsystemd=true\n' | sudo tee /etc/wsl.conf
#   then, back in PowerShell: `wsl --shutdown`, and reopen Ubuntu

# native Linux installs — the same commands as any Linux box
curl -fsSL https://get.docker.com | sh && sudo usermod -aG docker $USER
curl -fsSL https://ollama.com/install.sh | sh            # CUDA build
curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up

# verify the GPU, then pull models
nvidia-smi
ollama pull qwen3:8b && ollama pull bge-m3
```

- **GPU check:** `ollama run qwen3:8b` should load on the 2060. Check GPU visibility if it falls back to CPU.
- **Networking:** running Tailscale inside the distro puts the services straight on the tailnet. (Alternative: Tailscale on the Windows host + WSL2 **mirrored networking** on Windows 11.) Bind the lab to the tailnet only — never a public interface.
- Don't want to manage `dockerd`? Install Docker Desktop for Windows and turn on WSL integration for this distro instead; `docker` then works in the shell with GPU support and you can skip the systemd + Docker-Engine step.

**Tune WSL2 as an always-on runner.** Four settings stop Windows and the VM contending for resources and keep the box up headless:

```powershell
# 1. Windows host — resource caps + mirrored networking (size to your laptop)
@"
[wsl2]
memory=12GB            # leave Windows a few GB; this assumes a 16 GB machine
processors=6
swap=8GB
networkingMode=mirrored

[experimental]
autoMemoryReclaim=gradual
sparseVhd=true
"@ | Set-Content "$env:UserProfile\.wslconfig" -Encoding ascii

# 2. Don't let the laptop sleep on AC while it works
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0

# 3. Keep the distro up headless from login (systemd then runs docker/tailscale)
schtasks /create /tn "WSL runner" /sc onlogon /rl highest /f /tr "wsl -d Ubuntu -e sleep infinity"

wsl --update            # ensure a current kernel (needed for systemd + GPU)
wsl --shutdown          # apply .wslconfig
```
```bash
# 4. Inside WSL2 — start the services at boot, then verify after a reboot
sudo systemctl enable --now docker tailscaled
nvidia-smi && docker ps && tailscale status
```
Keep the repo, models and container volumes inside the Linux filesystem (`~/…`), never under `/mnt/c` — the cross-OS path is slow. Adjust `memory`/`processors` to your actual RAM and cores (cap WSL2 at roughly two-thirds, leaving Windows the rest).

Use the checked-in [Compose configuration](../docker-compose.yml) with the [2060 setup instructions](../README.md#2060-services-setup-wsl2). Published services bind to the configured tailnet IP and default to loopback. The [lab README](../lab/README.md) covers the separate lab configuration.

### 4.2 M1 — existing Python project

Use [orchestrator/pyproject.toml](../orchestrator/pyproject.toml) and the
checked-in lockfile. The [offline workflow](../.github/workflows/offline-safety.yml)
shows the Python version and locked installation. The dashboard keeps browser
test dependencies in a [separate environment](../dashboard/README.md#browser-regression-checks).

## 5. Model routing and cost

[litellm.config.yaml](../litellm.config.yaml) defines the local `glue` and
`embed` routes and hosted `planner` and `judge` routes. The current lab loop
does not send lab observations to these models. The dashboard can display
historical Langfuse sessions independently of the runner.

The 2060 serves `qwen3:8b` for local inference and `bge-m3-cpu` for embeddings.
The [stack setup script](../scripts/setup-2060.sh#L51) creates the CPU-only
model from `bge-m3`. Pulling the base model alone leaves the embed route
without its configured model.
This repository has no training job or approved training dataset. A dashboard
verdict does not grant permission to train on the underlying records.

Flows joins the highest-spend 200 sessions in its window by run ID. Run detail
uses the individual session around the run's timestamps. A dash denotes a
missing metric. A measured free call displays as `$0`. An untracked session
does not establish a cost for a particular database run.

## 6. From a lab record to a decision

1. A completed lab run has a redacted summary and deterministic signal evaluation. A stopped run has no completed signal summary.
2. The database supplies `needs_review` when the runner queues a verdict. The [read-only queue](../dashboard/README.md#human-review) includes pending rows across all dates.
3. A named reviewer inspects private evidence and records one decision. Confirmation requires an evidence reference and a recognised severity.
4. The dashboard counts unique, evidenced confirmations as findings. A confirmed lab record is still a lab result. Neither the dashboard nor the review archive submits reports.

## 7. Guardrails

| Control | What the current implementation covers |
|---|---|
| Scope | Both VAmPI endpoints must be in the allowlist before the database connection. An empty override denies all. A different program or scope also requires an [engagement record](engagement-readiness.md). The record cannot change the selected profile. The executor checks each request separately. |
| Pacing | The local rate limit and shared database policy both apply. The shared policy serialises participating live runners using the same database. |
| Stop | Local stop signals and the shared stop prevent further dispatch at checked boundaries. An in-flight request may complete. The [runner notes](../orchestrator/README.md#run-records) describe the race at the last check. |
| Privacy | Artifacts retain selected metadata and redacted values. Keep private artifacts, logs, credentials, dashboard exports and session links out of public reports and version control. |
| Isolation | The macOS decoder receives the current response, which can itself contain secrets. Its file and network checks are separate from the fixed [2060 guest trials](reproduction-isolation.md). Neither check establishes end-to-end isolation for live work. |

## 8. Evaluation and data handling

Keep [deterministic signal scores](../orchestrator/README.md#run-records)
separate from [reviewed dashboard scores](../lab/README.md#how-the-ground-truth-scores-a-run).
They use different denominators. Eval excludes unfinished runs and runs with
pending verdicts from recall and cost summaries. A missing cost stays unknown.
A false-positive count alone does not establish a false-positive rate.

For a fair comparison, record the fixture and ground-truth revisions, review
state, scoring definitions, sample counts, costs and missing data. Compare like
windows and preserve the control results. Dashboard demo values provide no
baseline evidence. Training and retrieval remain design ideas. Keep private
program data out of training sets, model prompts and hosted services unless
the data owner explicitly permits that use.

## 9. First-run checklist

Baseline evidence recorded for `345e536`. A check applies only to the observation
described. The service check covered the main Compose project, excluding the
separate lab and unrelated host services.

- [x] **Private service bindings.** The 2060 published five stack ports on its Tailscale address. The worker, ClickHouse, Redis and MinIO published none. Ollama listened on the Docker bridge.
- [x] **Usage accounting.** Calls, tokens and cost reconciled with step totals for five Langfuse sessions. One database run matched one free call with 142 tokens. Another lacked a trace. Four paid sessions had no corresponding run in the checked window.
- [x] **Offline safety rehearsal.** [CI run 49109369312](https://github.com/Thomasdaly/seccy/actions/runs/49109369312) passed the [mock rehearsal](../orchestrator/tests/test_safety_rehearsal.py), decoder checks and disposable database permission tests.
- [x] **Dashboard persistence.** The replacement container recovered two batches of health history and continued recording all nine services. [Deployment notes](../dashboard/README.md#deployment-and-verification)
- [x] **Synthetic isolation.** On 14 December 2026 the [rootless gVisor check](reproduction-isolation.md) passed twice on the 2060 and refused a synthetic environment leak between trials. The temporary runtime was removed.
- [ ] **General reproduction isolation.** The default backend failed to start a guest. The tested backend lacks upstream support. The independent check accepts only a fixed synthetic workload. A supported environment and verification of the full reproduction workflow remain open.
- [ ] **Lab comparison.** The [human review worksheet](lab-baseline.md) records the evidence gap and validates paired summaries. No eligible comparison with bare Strix was found. The required attended lab runs cannot be started by agents ([AGENTS.md](../AGENTS.md)).

### Separate follow-ups

- [x] **2060 checkout reconciled.** On 14 December 2026 the checkout fast-forwarded from `598b8e2` to `345e536`, matching the deployed dashboard. No containers were rebuilt. The Compose file validates and declares the `dashboard_health` volume and `DASHBOARD_HEALTH_DB`. The running container mounts the volume.
- [ ] Physical Android testing is deferred. [Browser and assistive technology evidence](dashboard-frontend-audit.md#cross-browser-checks) covers desktop engines and emulation.
- [x] **Engagement prerequisites.** [Engagement readiness](engagement-readiness.md) documents enrollment, scope, automation, data handling and disclosure. The [offline tests](../orchestrator/tests/test_engagement.py) were added after `345e536`. Check the [workflow for the revision under review](https://github.com/Thomasdaly/seccy/actions/workflows/offline-safety.yml?query=branch%3Amain) for the individual engagement tests.
