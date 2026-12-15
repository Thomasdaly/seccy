"""Check an offline, de-identified pair of human review summaries.

This checks arithmetic and comparability. It cannot verify signatures,
inspect underlying evidence, make a verdict or establish that a run happened.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

LAB = Path(__file__).resolve().parents[1] / "lab"
ARMS = ("seccy", "bare_strix")
# Pinned to the dashboard's matchable authorization findings for this revision.
TRUTH_SHA256 = "e83fd0a03f152517385b7e83593086134403c04cd7f4ee051d63d0c89f0f5ba7"
DENOMINATORS = {"vulnerable": 4, "control": 1}
# Counts reflect the dashboard's tie-breaking rules for overlapping endpoints.
OTHER_LIMITS = {"vulnerable": 2, "control": 0}
COUNTS = ("reviewed", "confirmed", "rejected", "authz_hits", "other_hits", "repeated_matches",
          "false_positives", "unmatched")


class Incomplete(ValueError):
    """Fixed, safe diagnostic. Never echo worksheet input."""


def worksheet():
    truth = hashlib.sha256((LAB / "ground-truth/vampi.yaml").read_bytes()).hexdigest()
    if truth != TRUTH_SHA256:
        raise Incomplete("ground truth changed, review denominators before comparison")
    services = yaml.safe_load((LAB / "docker-compose.lab.yml").read_bytes())["services"]
    vulnerable, control = (services[name] for name in ("vampi-vuln", "vampi-secure"))
    image = vulnerable["image"]
    if (image != control["image"] or not re.fullmatch(r"erev0s/vampi@sha256:[0-9a-f]{64}", image)
            or [s["environment"]["vulnerable"] for s in (vulnerable, control)] != ["1", "0"]):
        raise Incomplete("expected matched VAmPI twins")
    fixture = {"image": image, "truth_sha256": truth,
               "spec_sha256": hashlib.sha256((LAB / "specs/vampi-openapi3.yml").read_bytes()).hexdigest()}
    return {arm: {
        "fixture": fixture.copy(), "protocol_sha256": None, "review_sha256": None,
        "completed": False, "human_reviewed": False, "evidence_checked": False,
        "pending": None, "cost_usd": None,
        **{twin: dict.fromkeys(COUNTS) for twin in DENOMINATORS},
    } for arm in ARMS}


def check_fields(record, fields):
    if not isinstance(record, dict) or set(record) != set(fields):
        raise Incomplete("missing or unexpected fields")


def check_counts(twin, row):
    check_fields(row, COUNTS)
    if any(type(n) is not int or n < 0 for n in row.values()):
        raise Incomplete("all counts must be nonnegative integers")
    if row["reviewed"] != row["confirmed"] + row["rejected"]:
        raise Incomplete("decision totals do not reconcile")
    if (row["authz_hits"] > DENOMINATORS[twin] or row["other_hits"] > OTHER_LIMITS[twin]
            or (twin == "control" and row["unmatched"])):
        raise Incomplete("invalid twin classification")
    # Matched hits count distinct ground-truth entries. Repeated confirmations
    # can increase the decision total without increasing the hit count.
    matched = row["authz_hits"] + row["other_hits"]
    decisions = row["confirmed"] - row["false_positives"] - row["unmatched"]
    if matched + row["repeated_matches"] != decisions or (not matched and decisions):
        raise Incomplete("classifications do not reconcile with confirmations")
    return {**row, "authz_recall": f"{row['authz_hits']}/{DENOMINATORS[twin]}"}


def review(pair):
    template = worksheet()
    check_fields(pair, ARMS)
    summaries = {}
    for arm in ARMS:
        record = pair[arm]
        check_fields(record, template[arm])
        if record["fixture"] != template[arm]["fixture"]:
            raise Incomplete("fixture differs from this checkout")
        for key in ("protocol_sha256", "review_sha256"):
            if not isinstance(record[key], str) or not re.fullmatch("[0-9a-f]{64}", record[key]):
                raise Incomplete("missing protocol or review digest")
        if any(record[key] is not True for key in ("completed", "human_reviewed", "evidence_checked")):
            raise Incomplete("completed runs and human evidence review are required")
        if type(record["pending"]) is not int or record["pending"] != 0:
            raise Incomplete("unresolved review count")
        cost = record["cost_usd"]
        if cost is not None and (type(cost) not in (int, float) or not 0 <= cost <= sys.float_info.max):
            raise Incomplete("invalid or nonfinite cost")
        summaries[arm] = {"cost_usd": cost, **{
            twin: check_counts(twin, record[twin]) for twin in DENOMINATORS}}
    a, b = (pair[arm] for arm in ARMS)
    if a["protocol_sha256"] != b["protocol_sha256"] or a["review_sha256"] == b["review_sha256"]:
        raise Incomplete("need a shared protocol and two distinct reviews")
    return summaries


def unique_fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise Incomplete("duplicate worksheet field")
        result[name] = value
    return result


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--template"]:
            output = worksheet()
        elif len(sys.argv) == 1:
            raw = sys.stdin.buffer.read(65537)
            if len(raw) > 65536:
                raise Incomplete("worksheet too large")
            output = {"status": "summary arithmetic checked, human evidence not independently verified",
                      "summaries": review(json.loads(raw, object_pairs_hook=unique_fields))}
        else:
            raise Incomplete("usage: review_lab_baseline.py [--template]")
        print(json.dumps(output, allow_nan=False, indent=2))
    except Incomplete as exc:
        sys.exit(str(exc))
    except (ValueError, OSError, KeyError, TypeError, RecursionError, yaml.YAMLError):
        sys.exit("unable to read worksheet or local fixture metadata")
