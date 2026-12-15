# VAmPI human review worksheet

**Status on 14 December 2026 — no eligible comparison.** A read-only check of
the dashboard database found one completed lab run, four verdicts, no pending
labels and **zero decisions attributed to named reviewers**. No matching run
was marked as Strix. No private evidence was opened or changed. A closed
legacy verdict cannot establish human review by itself. The
[review function](../db/harness.sql#L190) applies only to pending rows.
Preserve the original history. Do not relabel a closed row or backfill a
reviewer's identity to fill the gap.

This worksheet checks a pair of completed, attended lab evaluations of
Seccy and bare Strix. [AGENTS.md](../AGENTS.md) prohibits agents from starting
the harness or contacting the lab. The [offline checker](../scripts/review_lab_baseline.py)
reads only local fixture metadata and a JSON summary on standard input.
It cannot produce the missing runs, make decisions or authenticate a reviewer.

## Evidence required for one pair

Keep the original records in private storage. Include no tokens, raw
exchanges, names, evidence paths, program data or service links in the
worksheet. Each digest is the lowercase SHA-256 of a complete private
document. Do not hash short personal identifiers in place of documents.

| Record | What the reviewer checks |
|---|---|
| Shared protocol | A single dated plan specifies both software revisions, model and cost assumptions, sample count, matched time and resource budgets, starting fixture state, reset evidence, equivalent synthetic account roles, control coverage and scoring rules. Record the order and any deviations. |
| Fixture provenance | Verify both twins used the pinned VAmPI image with opposite vulnerability flags. Match the recorded image, ground truth and spec to the worksheet. A digest in the template describes the checkout and cannot prove what actually ran. |
| Two private review records | Each includes its run identifiers, timestamps, completion state, review coverage for both twins, decisions, evidence checks, named reviewer and decision times. The reviewer records the protocol digest and signs off on that arm. Keep refusals and stopped work in the audit trail. |
| Independent comparison | A person checks both signed reviews against their evidence and the protocol. Record any mismatch, incomplete control or missing observation. Do not substitute demo data, deterministic signals or old anonymous labels. |

If either review is missing or conditions differed, leave the pair open.
Use one worksheet per pair. One pair is descriptive and cannot establish a
repeatable advantage.

## Fill and check the worksheet

From the repository root, generate an empty worksheet into a new private
directory outside the checkout. The command prints that directory's path.

```bash
work=$(mktemp -d /tmp/seccy-review.XXXXXXXX) || exit 1
orchestrator/.venv/bin/python -I scripts/review_lab_baseline.py --template > "$work/pair.json"
printf '%s\n' "$work"
```

Fill both arms from the reviewed summaries. Use the same `protocol_sha256`
and each arm's distinct `review_sha256`. Set `completed`, `human_reviewed`
and `evidence_checked` to true only when substantiated. `pending` must be
zero across both twins and all dates. Use `null` for unknown total USD spend.
Zero means measured zero. A missing observation must never become a zero
count. Leave the worksheet unfinished if a count is unavailable.

Use the [dashboard classification rules](../dashboard/README.md#orchestrator-contract)
for each twin. Review control observations separately even if the runner
stored them alongside the primary observation. A control signal alone
cannot count as a reviewed decision.

| Field | Definition per twin |
|---|---|
| `reviewed` | All decisions, equal to `confirmed` plus `rejected` |
| `confirmed` | Human confirmations with independently inspected evidence |
| `rejected` | Human rejections, kept separate from ground-truth false positives |
| `authz_hits` | Distinct matched authorization findings. Recall divides by four on the vulnerable twin and one on the control. |
| `other_hits` | Distinct matched findings outside authorization. The current classifier can match two on the vulnerable twin and none on the control. |
| `repeated_matches` | Additional confirmations of the same matched finding on this twin |
| `false_positives` | Confirmed verdicts classified as false positives by ground truth. Count verdicts, not a rate. |
| `unmatched` | Confirmed vulnerable-twin verdicts needing separate triage. This is zero on the control. |

Each confirmation must appear once across the last five categories.
The checker rejects unresolved reviews, mismatched digests, duplicate JSON
fields and impossible totals. It outputs fractions and counts independently
for each twin, preserving unknown costs and omitting private document digests.

```bash
orchestrator/.venv/bin/python -I scripts/review_lab_baseline.py < "$work/pair.json"
```

The checker verifies the summary's consistency. A reviewer must still verify
the underlying records. Keep the checklist open until that verification is
documented, including the two reviewed results and their limitations.
