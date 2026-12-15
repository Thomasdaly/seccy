# Seccy

Seccy is an authorization-testing harness for a private lab. The M1 runs the
Python orchestrator. The 2060 hosts the dashboard and supporting services in WSL2.
The runner currently supports the VAmPI twins. A lab result or a dashboard
finding alone cannot establish eligibility for a bounty.

## Progress

The [Offline safety runs on main](https://github.com/Thomasdaly/seccy/actions/workflows/offline-safety.yml?query=branch%3Amain)
show test results by revision. Deployment observations below refer to
`345e536` on 14 December 2026. See the
[first-run checklist](docs/harness-stack-guide.md#9-first-run-checklist)
for what each check proves and what remains open.

- [x] [Offline safety](https://github.com/Thomasdaly/seccy/actions/runs/49109369312) passed, including simulated stops, scope denials and database role boundaries.
- [x] The [dashboard](dashboard/README.md) retained health history across container replacement. Run details distinguish missing usage from measured zero cost.
- [x] [Accessibility checks](docs/dashboard-frontend-audit.md#cross-browser-checks) covered 90 browser views, simulated touch and an Orca keyboard walkthrough.
- [ ] Physical Android verification is deferred.
- [x] Two [synthetic isolation trials](docs/reproduction-isolation.md) passed on the 2060. A third guest correctly refused a synthetic environment leak.
- [ ] General reproduction isolation remains open. The tested gVisor backend is unsupported upstream.
- [ ] A [matched lab comparison](docs/lab-baseline.md) still needs two human-reviewed records.
- [x] The [engagement check](docs/engagement-readiness.md) validates the configured scope, rate and any required operator record before connecting. The CLI still supports only the two VAmPI lab endpoints.

**Deployment note.** GitHub still defaults to `master`. Use `main` for this
revision. On 14 December 2026 the 2060 checkout moved to `345e536`, matching
the deployed dashboard, and its Compose file declares the
[`dashboard_health` volume and database path](dashboard/README.md#config).

## Repository map

- `docker-compose.yml`, `litellm.config.yaml` — services on the 2060 (WSL2)
- [Orchestrator](orchestrator/README.md) — Python 3.13 project, redacted artifacts and human review
- [Lab](lab/README.md) — VAmPI twins, optional crAPI fixtures and scoring rules
- [Dashboard](dashboard/README.md) — read-only console at `http://<TAILNET_IP>:8080`
- `db/harness.sql` — findings schema (runs → verdicts, guardrail events) + the dashboard's read-only role
- [Engagement readiness](docs/engagement-readiness.md) — operator attestations, refusal conditions and offline tests
- [Stack guide](docs/harness-stack-guide.md) and [review kit](docs/codex-review-kit.md) — design, safety checks and review process

Keep credentials, evidence and private program details outside version control.

## 2060 services setup (WSL2)

The five published services use `TAILNET_IP` and fall back to loopback.
The worker, ClickHouse, Redis and MinIO have no published host ports.
The following systemd settings require administrator access.

```bash
# Ollama: listen on the docker0 bridge so the LiteLLM container can reach it,
# without exposing it on the LAN or tailnet
sudo systemctl edit ollama
#   [Unit]
#   After=docker.service
#   [Service]
#   Environment="OLLAMA_HOST=172.17.0.1:11434"
echo 'export OLLAMA_HOST=172.17.0.1:11434' >> ~/.bashrc   # so the ollama CLI finds it

# Docker: wait for tailscale0 to have its IP before starting containers bound to it
sudo systemctl edit docker
#   [Unit]
#   After=tailscaled.service
#   Wants=tailscaled.service
#   [Service]
#   ExecStartPre=-/usr/bin/timeout 30 /bin/sh -c 'until ip -4 addr show tailscale0 | grep -q inet; do sleep 1; done'
#   (no `$` — systemd would expand it; leading `-` so a timeout doesn't block Docker)

sudo systemctl daemon-reload && sudo systemctl restart ollama docker
```

Then fill `.env` from `.env.example` and `docker compose up -d`.
