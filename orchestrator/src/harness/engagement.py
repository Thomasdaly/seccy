"""Refuse non-lab runs unless a reviewed engagement record authorizes them.

The private lab (``--program lab`` against the two VAmPI twins) needs no
record. Any other program label or scope entry requires the file named by
``HARNESS_ENGAGEMENT_FILE``. The file must live outside this repository so
program details never reach version control. See docs/engagement-readiness.md.

The record is an operator attestation, not proof of authorization: it makes
the runner refuse when the operator has not written down enrollment, scope,
automation terms, pacing, data handling and the disclosure channel, or when
the configured run exceeds what was written down.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import stat
import sys
from pathlib import Path

import yaml

from .config import LAB_HOST, REPO
from .guardrails import RateLimiter, ScopeAllowlist

LAB_PROGRAM = "lab"
LAB_SCOPE = frozenset({f"{LAB_HOST}:5061", f"{LAB_HOST}:5062"})
ENV_VAR = "HARNESS_ENGAGEMENT_FILE"
_MAX_RECORD_BYTES = 64 * 1024

_TEXT_FIELDS = ("program", "platform", "policy_url", "data_handling", "disclosure_channel", "reviewed_by")
_DATES = ("enrolled_on", "reviewed_on", "expires_on")
_PERMISSIONS = ("automation_permitted", "test_accounts_owned")
_SCOPE_FIELDS = ("scope", "out_of_scope")
# Optional. Absent means no model, embedding or Qdrant use for a non-lab program.
MODEL_PERMISSION = "model_data_permitted"
_FIELDS = {*_TEXT_FIELDS, *_DATES, *_PERMISSIONS, *_SCOPE_FIELDS, "max_rps", MODEL_PERMISSION}


class EngagementRefused(Exception):
    """Invalid local settings or a missing, invalid or insufficient record."""


class _RecordLoader(yaml.SafeLoader):
    """Check the original fields before YAML merges or coerces their values."""

    def compose_node(self, parent, index):
        event = self.peek_event()
        if event.anchor is not None or event.tag is not None:
            raise EngagementRefused("engagement record: write fields without YAML anchors, aliases or tags")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, value in node.value:
            if (not isinstance(key, yaml.ScalarNode) or key.tag != "tag:yaml.org,2002:str"
                    or key.value not in _FIELDS or key.value in seen):
                raise EngagementRefused("engagement record: unknown or duplicate field")
            name = key.value
            seen.add(name)
            if name in _PERMISSIONS or name == MODEL_PERMISSION:
                if not isinstance(value, yaml.ScalarNode) or value.value != "true" or value.style is not None:
                    raise EngagementRefused(f"engagement record: {name} must be true")
            if name == "max_rps":
                decimal = r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?"
                if not isinstance(value, yaml.ScalarNode) or not re.fullmatch(decimal, value.value):
                    raise EngagementRefused("engagement record: max_rps must be a decimal number")
        return super().construct_mapping(node, deep=deep)


def _date(record: dict, name: str) -> dt.date:
    value = record.get(name)
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            value = dt.date.fromisoformat(value)
        except ValueError:
            value = None
    if type(value) is not dt.date:
        raise EngagementRefused(f"engagement record: {name} must be an ISO date")
    return value


def _entries(value: object, name: str) -> set[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise EngagementRefused(f"{name} must be a list of host:port entries")
    try:
        if any(re.search(r"[\s*%\\/?#@]|\.:", item) for item in value):
            raise ValueError
        return ScopeAllowlist(value).entries
    except ValueError:
        raise EngagementRefused(f"{name} has an invalid host:port entry") from None


def load_record(path: str | os.PathLike[str]) -> dict:
    try:
        resolved = Path(path).expanduser().resolve()
        # samefile also catches case variants on a case-insensitive volume.
        if resolved.is_relative_to(REPO.resolve()) or any(p.samefile(REPO) for p in resolved.parents):
            raise EngagementRefused("engagement record must be stored outside the repository")
        metadata = resolved.stat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise EngagementRefused("engagement record could not be read")
        # Reject a file swapped between the path checks and the actual read.
        fd = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            opened = os.fstat(fd)
            if not os.path.samestat(metadata, opened) or opened.st_nlink != 1:
                raise EngagementRefused("engagement record changed during inspection")
            data = handle.read(_MAX_RECORD_BYTES + 1)
    except (OSError, RuntimeError, ValueError):
        raise EngagementRefused("engagement record could not be read") from None
    if len(data) > _MAX_RECORD_BYTES:
        raise EngagementRefused("engagement record exceeds 64 KiB")
    try:
        record = yaml.load(data.decode("utf-8"), Loader=_RecordLoader)
    except (yaml.YAMLError, ValueError, OverflowError, RecursionError):
        raise EngagementRefused("engagement record is not valid YAML") from None
    if not isinstance(record, dict):
        raise EngagementRefused("engagement record must be a mapping")
    return record


def check(program: str, scope_allowlist: list[str], rate_limit_rps: float,
          *, today: dt.date | None = None, environ: dict | None = None) -> dict | None:
    """Return None for a lab run, the validated record otherwise, or raise."""
    requested = _entries(scope_allowlist, "configured scope")
    if not requested:
        raise EngagementRefused("configured scope is empty")
    try:
        RateLimiter(rate_limit_rps)
    except (ValueError, OverflowError):
        raise EngagementRefused("configured rate must be finite and positive") from None
    if program == LAB_PROGRAM and requested <= LAB_SCOPE:
        return None
    environ = os.environ if environ is None else environ
    path = environ.get(ENV_VAR)
    if not path:
        raise EngagementRefused(f"non-lab run requires {ENV_VAR}; see docs/engagement-readiness.md")
    record = load_record(path)

    for name in _TEXT_FIELDS:
        value = record.get(name)
        if not isinstance(value, str) or not value.strip():
            raise EngagementRefused(f"engagement record: {name} is required")
    if record["program"] != program:
        raise EngagementRefused("engagement record: program does not match --program")
    if program == LAB_PROGRAM:
        raise EngagementRefused("engagement record: use a program label other than 'lab'")

    today = today or dt.date.today()
    enrolled, reviewed, expires = (_date(record, name) for name in _DATES)
    if enrolled > today or reviewed > today:
        raise EngagementRefused("engagement record: enrolled_on and reviewed_on cannot be in the future")
    if expires < today:
        raise EngagementRefused("engagement record has expired; re-read the program policy and renew it")
    if reviewed < enrolled:
        raise EngagementRefused("engagement record: reviewed_on predates enrolled_on")

    for name in _PERMISSIONS:
        if record.get(name) is not True:
            raise EngagementRefused(f"engagement record: {name} must be true")

    max_rps = record.get("max_rps")
    if type(max_rps) not in (int, float) or not 0 < max_rps <= sys.float_info.max:
        raise EngagementRefused("engagement record: max_rps must be a positive number")
    if rate_limit_rps > max_rps:
        raise EngagementRefused("configured rate exceeds the engagement record's max_rps")

    in_scope, excluded = (_entries(record.get(name), name) for name in _SCOPE_FIELDS)
    if not requested <= in_scope:
        raise EngagementRefused("configured scope includes an entry the engagement record does not list")
    if in_scope & excluded:
        raise EngagementRefused("engagement record: scope overlaps out_of_scope")
    if any(entry.rsplit(":", 1)[0] == LAB_HOST for entry in in_scope):
        raise EngagementRefused("do not mix lab hosts with an external engagement")
    return record


def model_use_permitted(program: str, *, environ: dict | None = None, today: dt.date | None = None) -> bool:
    """True for the private lab, or a valid unexpired record that sets model_data_permitted: true."""
    if program == LAB_PROGRAM:
        return True
    environ = os.environ if environ is None else environ
    path = environ.get(ENV_VAR)
    if not path:
        return False
    try:
        record = load_record(path)
        if record.get("program") != program or record.get(MODEL_PERMISSION) is not True:
            return False
        today = today or dt.date.today()
        return _date(record, "expires_on") >= today
    except EngagementRefused:
        return False


def require_model_use(program: str, *, environ: dict | None = None, today: dt.date | None = None) -> None:
    """Refuse model, embedding and Qdrant use for program data unless the record permits it.

    The message names no program, scope or record content.
    """
    if not model_use_permitted(program, environ=environ, today=today):
        raise EngagementRefused(
            "model, embedding and vector-store use needs an engagement record that sets "
            f"{MODEL_PERMISSION}: true; see docs/engagement-readiness.md")
