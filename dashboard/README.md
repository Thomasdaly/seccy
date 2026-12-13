# dashboard

Read-only web console for the 2060 stack: **health, trends, flows, findings, eval, raw data**.
Runs as a Compose service on the 2060 at `http://<TAILNET_IP>:8080` with a
loopback fallback when `TAILNET_IP` is unset. Use any username and
`DASHBOARD_PASSWORD` as the password.

## Deployment and verification

- [x] Dashboard image `345e536` passed its authenticated health and run checks
  on the 2060. The public health endpoint answered and protected routes refused
  unauthenticated requests.
- [x] After replacement, the dashboard recovered both earlier sample batches
  from the named volume and continued writing. The previous in-memory history
  was lost at the upgrade. The other eight containers stayed running.
- [x] [Browser and screen reader checks](../docs/dashboard-frontend-audit.md#cross-browser-checks)
  covered Chromium, Firefox, WebKit and Orca.
- [ ] Physical Android testing is deferred.

Before a rebuild, check that the source revision includes both the volume mount
and `DASHBOARD_HEALTH_DB`. On 14 December 2026 the 2060 checkout moved to
`345e536`, matching the deployed image, and declares both. The setup script below provisions the **whole stack**.

```bash
# on the 2060: set DASHBOARD_PASSWORD and DASHBOARD_DB_PASSWORD in .env, then
sudo bash scripts/setup-2060.sh

# anywhere, no stack needed: synthetic data to see every view populated
cd dashboard && pip install -r requirements.txt
DASHBOARD_DEMO=1 LITELLM_CONFIG=../litellm.config.yaml uvicorn app:app --port 8080
```

FastAPI serves the API and local [static files](static/). The SVG charts use
no CDN or frontend build step. An explicit route probe can call hosted providers.

## Browser regression checks

Run from the repository root on macOS or Linux with Python 3.13. The test
starts its own demo server on an ephemeral loopback port and restricts browser
requests to GETs against that server. The browser engines are test dependencies
and stay out of the dashboard image.

```bash
python3.13 -m venv dashboard/.venv
dashboard/.venv/bin/python -m pip install -r dashboard/requirements.txt playwright==1.65.2
dashboard/.venv/bin/python -m playwright install --only-shell chromium firefox webkit
dashboard/.venv/bin/python dashboard/browser_check.py
```

The [frontend audit](../docs/dashboard-frontend-audit.md#cross-browser-checks)
describes the screen sizes, interaction checks and limits of this test.

## What it tracks and why

Each view answers one question, and each metric ties back to a principle in
`docs/harness-stack-guide.md`.

| View | Question | Data |
|---|---|---|
| **Health** | Is the stack up right now? | 30 s probes of LiteLLM, Ollama, Qdrant, Langfuse, Postgres and Langfuse v4's worker, ClickHouse, Redis and MinIO, with 24 h uptime strips. Ollama residency per route: CPU-by-design embeddings are fine, partial offload of qwen3:8b on 6 GB is expected, 0% VRAM on a GPU model means CUDA fallback. Disk, route config. |
| **Trends** | Is it getting cheaper and better? | Spend, calls, tokens and errors from Langfuse `v2/metrics`, plus the highest model p95 for each route. The view shows the UTC bounds of the data window, including the current partial bucket. Also shows unique findings over time and **cost per finding** (principle 5). |
| **Flows** | Where do the work and money go? | Calls → tokens → spend split per tier (principle 2: glue does the volume, the judge is rare but owns the spend). Agent funnel: operations → probes → executed → interesting → judged → confirmed → evidenced → unique, with the **evidence gate** called out (principle 3). Per-step and per-run spend. Scope, rate-limit and kill-switch events (guide §7). |
| **Findings** | What did the harness find? | Confirmed verdicts, severity and most-hit endpoints for the selected range. Verdicts are delivered in pages of 50. The **Needs review** filter covers all dates, oldest first. Search shows the full matching count, and CSV export includes all matches for the active filter and search. |
| **Eval** | Is the harness actually right? | Lab runs scored on `lab/ground-truth/*.yaml` (lab/README.md): **recall** on authz bugs, **false positives** on `negatives` and VAmPI's secure twin, **cost per confirmed bug**. Recall per run, a coverage matrix (ground-truth entry × last runs) and a scored-runs table. |
| **Raw** | What's behind the numbers? | Langfuse generations and root traces (cursor-paged `v2/observations`), every harness table, Qdrant points, and a read-only SQL console. |

The **Stack checks** panel turns those principles into pass/fail checks:
services reachable, routes concrete (it flags placeholder models like `claude-<current>`),
local models resident, tracing flowing, judge ≤10% of calls, no confirmed verdict
without evidence, scope denials, kill switch, 24 h spend vs `DASHBOARD_BUDGET_24H_USD`, disk.

Click any run (Flows, Eval, a verdict) for its **run page**: funnel, spend by step
from its Langfuse session, every verdict, guardrail events and, on lab targets,
which ground-truth bugs it missed and where it raised false positives. The URL
carries `run=<id>`, so it can be shared.

The Flows list joins runs to the 200 highest-spend Langfuse sessions in the
selected window. Open a tracked run to see its calls, tokens and spend by
step and route, including five minutes on either side of the run. A dash
means the metric was unavailable. A measured zero cost displays as `$0`.

**Eval** selects runs by start time and includes all verdicts on those runs.
Pending reviews keep a finished run out of recall and cost-per-bug summaries
until its last decision is recorded. **Trends** counts findings by decision
time. **Flows** counts guardrail events by event time. Both include the start
of the displayed window and exclude its end. The recent events table shows
the latest 25 events while the totals cover the full window.

## Orchestrator contract

The dashboard reads the upstream services. The Flows view relies on this data:

1. **Write the run schema** in `db/harness.sql` (guide §8 plus `guardrail_events`).
   A finding requires `verdicts.label = 'confirmed'`, a nonblank `evidence_ref` and
   `is_duplicate = false`.
2. **Tag every LiteLLM call** with its run and loop step:
   ```python
   litellm.completion(model="judge", messages=...,
       metadata={"session_id": run_id, "generation_name": "judge_finding"})
   ```
   `session_id` joins Langfuse spend to `harness.runs.id` (per-run cost, cost per
   finding). `generation_name` names the rows in the Steps table: use names like
   `classify_op`, `plan_probes`, `observe`, `judge_finding`, `dedup_embed`.
3. **Log guardrails** in `guardrail_events`. The runner records `rate_limited`
   with the allowed host and port, `scope_denied` without the rejected host,
   and `kill_switch` with the stop reason. Pre-connection refusals create no
   run or event rows.
4. **Name lab targets** so the Eval tab can score them: set `runs.target` to the
   base URL the run attacked (`http://$TAILNET_IP:5061`, `:5062` for VAmPI's secure
   twin, `:8888` for crAPI) or a name whose first token is the lab name (`vampi`,
   `vampi-control`, `crapi.lab`). Write `operations.path` as the spec's path template
   or the concrete path; both match. Eval scores confirmed verdicts with evidence.
   On the vulnerable twin, an authz entry is a true positive, a `negatives` entry
   is a false positive, a `scope: other` entry is recorded separately, and an
   unmatched verdict needs triage. On the control twin, a matching `gated: false`
   entry keeps its `authz` or `other` classification. Other verdicts count as
   false positives. The most specific path template wins. At equal specificity
   on the vulnerable twin, an authz match takes precedence over a negative, and
   a negative takes precedence over a `scope: other` match.
   Entries without a fixed endpoint (`* (Authorization: Bearer)`) are listed as
   manual and left out of the recall denominator.

## Human review

Open **Findings → Needs review**, select a verdict, and note its ID and run.
Use the evidence reference to inspect the [redacted summary](../orchestrator/README.md#run-records)
on the runner. It omits the request values needed to reconstruct an exchange.
Confirm only after independently verifying the evidence and impact.
The dashboard has read-only access and uses a shared viewer password.
Browser decisions would require individual authentication and a write API
that can attribute each decision to the signed-in reviewer.

An operator can grant the `harness_reviewer` group to an existing individual
PostgreSQL login. Use that login to record one decision per pending verdict.
In `psql`, set `verdict_id` to the ID from the drawer, then run one of:

```sql
SELECT harness.review_verdict(:'verdict_id'::bigint, 'confirmed', 'medium');
SELECT harness.review_verdict(:'verdict_id'::bigint, 'rejected');
```

Confirmation requires a nonblank evidence reference and a severity from
`critical`, `high`, `medium`, `low` or `info`. Rejection takes no severity.
The function returns `true` if it recorded the decision and `false` if the
verdict is missing, already closed, or missing required evidence. The
dashboard shows the reviewer login and decision time on reviewed verdicts.
Existing decisions retain their labels and any existing evidence.

## Security

- Bound to `TAILNET_IP` with a loopback fallback. Basic auth in live mode on every route
  except `/healthz`. Strict CSP (`default-src 'self'`); untrusted strings
  (generations, payloads, hosts) are rendered with `textContent` only.
- Gets only the secrets it reads with (no `env_file`): the LiteLLM key for the
  route list, the Langfuse project keys, and its own DB password.
- Postgres access is the `dashboard_ro` role with `SELECT` on `harness` tables
  and read access to the shared stop state. The role has a read-only default,
  a 5 s statement timeout, and no grants on the `langfuse` database. The SQL
  console allows one read statement and rolls back its read-only transaction.
- **Probe routes** on the Health tab calls LiteLLM `/health`, which sends one
  tiny real request per route. Hosted routes cost a fraction of a cent.

## Config

| Env | Default | |
|---|---|---|
| `DASHBOARD_PASSWORD` | — | Required in live mode. Explicit demo mode can run without a password. |
| DASHBOARD_DATABASE_URL | — | Optional full connection string for dashboard_ro. |
| DASHBOARD_DB_HOST, DASHBOARD_DB_PASSWORD | — | Connection fields used by Compose. |
| `LITELLM_URL`, `LITELLM_MASTER_KEY` | `http://litellm:4000` | |
| `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | `http://langfuse:3000` | v4 API (`v2/metrics`, `v2/observations`) |
| `LANGFUSE_UI_URL` | `LANGFUSE_HOST` | for "Open in Langfuse" links |
| `QDRANT_URL`, `OLLAMA_URL` | compose names | |
| `PROBE_LANGFUSE_WORKER`, `PROBE_CLICKHOUSE`, `PROBE_REDIS`, `PROBE_MINIO` | unset = not probed | liveness only, no credentials |
| `LITELLM_CONFIG` | `litellm.config.yaml` | used for route→tier mapping when LiteLLM is down |
| `LAB_GROUND_TRUTH` | `../lab/ground-truth` | ground-truth YAML for the Eval tab; compose mounts it read-only. Re-read when a file changes. |
| `TAILNET_IP` | — | substituted into the ground-truth `base_url`s to match `runs.target` |
| `DASHBOARD_BUDGET_24H_USD` | unset = no check | 24 h LLM spend budget for the stack check |
| `DASHBOARD_HEALTH_DB` | unset outside Compose | Local SQLite file for 24 h health observations. Compose mounts a dedicated `dashboard_health` volume, which survives container replacement. |
| `DASHBOARD_DEMO=1` | off | synthetic data |

Health retains up to 24 hours of observed service status, reachability, and probe latency.
The incident timeline shows the latest service changes and availability changes for Langfuse
metrics and traces and the findings database. Unobserved intervals appear blank. The prior
state of each source lets the timeline recognise outages that began before the window. If
the history file cannot be written, the dashboard keeps polling and saves buffered observations
when storage recovers. Demo history is synthetic. Some upstream reads use 30–60 s caching.
