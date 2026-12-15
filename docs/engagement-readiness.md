# Engagement readiness

**The CLI supports only the private VAmPI twins.** An engagement record
documents the operator's review. It cannot grant permission or redirect the
runner to another system.

At startup, the [runner](../orchestrator/src/harness/loop.py) checks the local
stop, then the [engagement record](../orchestrator/src/harness/engagement.py)
and the selected profile's hosts. It does this before connecting to the
policy database or sending any requests. The offline inventory skips these
checks because it only reads the vendored specification.

| Configuration | Result at startup |
|---|---|
| `--program lab` and both VAmPI entries only | No record required. The shared stop and other dispatch controls still apply. |
| Empty scope, invalid rate or missing twin | Refused before connecting. Both twins are required by the VAmPI profile. |
| Another program label or any other host or port | Requires a matching record outside the checkout. Even a valid record cannot enable an external target with this CLI. |

## Before writing the record

Confirm each item against the program's current policy page. Re-check it
whenever the policy changes or the record expires. Unverified candidates are
listed in [candidate programs](candidate-programs.md).

1. **Enrollment.** You have joined the program on its platform, or you hold a
   signed statement of work. Private invitations count only after you accept them.
2. **Scope.** List each host and port the policy names as in scope. Record
   exclusions separately. Wildcard scope needs a specific host for each entry.
   Never add assets that the policy only implies.
3. **Automation.** The policy must permit automated testing. Set `max_rps`
   at or below the policy's limit. Resolve any uncertainty with the program
   before proceeding.
4. **Accounts.** Use accounts you own and created for testing. If another
   person's data appears, stop. Do not modify or retain it. Follow the
   program's incident reporting instructions.
5. **Data handling.** State where artifacts live, who can read them and when
   you delete them. Keep program data out of model prompts, hosted services
   and training sets unless the program explicitly permits that use. The
   current lab loop sends nothing to models.
6. **Disclosure.** Name the private reporting channel. Do not disclose
   publicly without the program's written consent.
7. **Review.** A named person confirms every finding by reproducing it by hand
   before submission. Lab signals and dashboard counts are not reports.

## Record format

Store the record outside this repository, for example under
`~/.config/seccy/engagements/`. Restrict access to the reviewer and operator.
The runner checks the resolved path and requires a regular UTF-8 file with
one hard link, no larger than 64 KiB. Use one YAML mapping with each field
below exactly once. Unknown fields, merges, anchors, aliases and explicit
tags are refused. The example uses fictional values.

```yaml
program: example-program            # must equal --program; cannot be "lab"
platform: example-platform          # the platform, or "direct" for a statement of work
policy_url: https://example.invalid/policy
enrolled_on: 2026-12-01             # not in the future
reviewed_on: 2026-12-10             # policy last read; not before enrolment
expires_on: 2027-01-10              # the runner refuses after this date
reviewed_by: your-name
automation_permitted: true          # must be exactly true
test_accounts_owned: true           # must be exactly true
max_rps: 2                          # HARNESS_RATE_LIMIT_RPS must not exceed this
scope:                              # HARNESS_SCOPE_ALLOWLIST must be a subset
  - api.example.invalid:443
out_of_scope:                       # may be empty; must not overlap scope
  - admin.example.invalid:443
data_handling: Artifacts stay on the M1 and are deleted 30 days after the report closes.
disclosure_channel: Platform report form
```

**Model use.** Add `model_data_permitted: true` only when the program explicitly
permits sending its data to models, embeddings or Qdrant. Without it, the
runner refuses to build the model client or Qdrant dedup for that program. The
private lab is exempt. Any other value (`false`, `yes`, quoted `'true'`) is
refused. The field is optional, and the startup check does not require it.

Use plain `true` for each attestation and a positive decimal number for the
rate. Dates use `YYYY-MM-DD`. The expiry date is inclusive, using the
runner's local calendar at startup. This is a startup check, so a policy
change during a run requires an operator stop.

The configured scope must be a nonempty subset of `scope`. List explicit
hosts and ports without wildcards, URL components or trailing DNS dots.
The lab host cannot appear in an external scope. Scope checks compare
host and port entries. The operator must review any additional restrictions
on paths, actions, dates and data handling. The checker does not fetch
`policy_url` or verify what the policy says.

## Offline verification

From `orchestrator/`, run the synthetic tests with the locked environment.

```bash
.venv/bin/python -m unittest discover -s tests -p test_engagement.py -v
```

The [tests](../orchestrator/tests/test_engagement.py) use temporary records
and block network and database access in CLI checks. They cover conflicting
permissions, missing fields, date and rate boundaries, excluded hosts and
invalid paths. They do not establish reproduction isolation or a measured
baseline. See the [first-run checklist](harness-stack-guide.md#9-first-run-checklist).
