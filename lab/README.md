# lab — offline target range

The private lab provides known ground truth for measuring recall, false-positive
counts and cost per confirmed bug. The [dashboard](../dashboard/README.md#orchestrator-contract)
can classify records for both fixtures. The runner supports VAmPI only.

## Evaluation progress

- [x] VAmPI and crAPI have checked-in ground truth. The VAmPI spec is vendored.
- [x] [Offline tests](../orchestrator/tests/test_scoring.py) exercise deterministic
  scoring. [Dashboard tests](../db/test_review_permissions.py) cover the review
  queue and run totals using disposable PostgreSQL data.
- [ ] A matched, human-reviewed comparison with bare Strix is still missing.
  The [review worksheet](../docs/lab-baseline.md) covers evidence, fixture
  matching and an offline consistency check for the two summaries.

Lab results are practice data. They establish no claim against a third party.

> **Safety.** These intentionally insecure applications belong on a private
> network. VAmPI binds to `TAILNET_IP` with a loopback fallback. The lab has
> its own Compose project. The service-stack port check did not cover the lab.
> Never publish these applications on a public or wildcard interface.

## Targets

| Target | Why | Weight | Spec | Ground truth |
|---|---|---|---|---|
| **VAmPI** | Tiny Flask API, OWASP API Top 10, OpenAPI3 spec, and a `vulnerable=0/1` toggle. The default day-to-day target. | ~2 containers, <0.5 GB | `specs/vampi-openapi3.yml` (committed) | `ground-truth/vampi.yaml` |
| **crAPI** | Realistic multi-service app with documented BOLA/BFLA/mass-assignment challenges. The harder, more lifelike run. | ~10 containers, ~2 GB | fetched by `crapi/setup.sh` | `ground-truth/crapi.yaml` |

Chosen over the alternatives (vAPI, Damn Vulnerable RESTaurant, Pixi,
InsecureAPI, DVGA) because these two pair a **machine-readable OpenAPI spec**
(surface mapping) with **documented, per-endpoint authz ground truth** — the two
things the eval needs. VAmPI's secure twin is the clincher: a same-surface
control for false positives that the others don't give.

## Run it (on the 2060)

```bash
cd ~/harness
git status -sb   # verify the intended branch and revision before using this checkout

# VAmPI — light, default. Vulnerable twin on :5061, secure control on :5062.
docker compose -f lab/docker-compose.lab.yml --profile vampi up -d
curl -s "http://$TAILNET_IP:5061/createdb"      # seed dummy users + books (both twins)
curl -s "http://$TAILNET_IP:5062/createdb"

# crAPI — heavy, opt-in. Fetches upstream compose pinned to a tag, binds to tailnet.
bash lab/crapi/setup.sh up                        # web on :8888
# ... run an eval ...
bash lab/crapi/setup.sh down                      # or `down -v` to wipe data
```

Tear VAmPI down with `docker compose -f lab/docker-compose.lab.yml --profile vampi down`.

## How the ground truth scores a run

Each `ground-truth/*.yaml` lists the known flaws with their OWASP-API category
and a `scope`:

- `scope: authz` — broken object/function-level authorization. **This is what the
  harness is built to find**, so these are the recall denominator.
- `scope: other` — a real bug (SQLi, SSRF, NoSQL, weak-JWT, enumeration) that an
  authorization tester isn't designed to catch. Listed for completeness; a miss
  here is **not** counted against the harness.

Eval measures recall over distinct `authz` entries with matchable endpoints. On
the secure twin, only entries marked `gated: false` contribute to recall.
Eval includes confirmed verdicts with a nonblank evidence reference. Recall and
cost per bug require a completed run with no pending decisions, including older
decisions outside the selected range. Negative endpoints and gated
findings on the secure twin contribute to false positives. The dashboard flags
unmatched verdicts on the vulnerable twin for triage. Cost per confirmed bug
divides the run's Langfuse spend by the distinct matched confirmed bugs, including
matches outside the recall denominator. Missing spend or zero matches leaves
cost per bug unavailable.

The orchestrator also produces a deterministic signal evaluation for completed
runs. It uses finding IDs and its own ground-truth denominator. A signal on the
secure twin for a gated finding counts as a false positive. The finding stays
in the authz denominator if applicable and earns no recall credit. See the
[orchestrator README](../orchestrator/README.md).

Ground truth describes expected outcomes. A match, a signal and a nonblank
reference each answer different questions. The [redacted run records](../orchestrator/README.md#run-records)
omit details needed to reconstruct a request. Review the evidence independently.
