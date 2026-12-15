"""Operation-level idempotency for shift report creation."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import asdict
from hashlib import sha256

from app.domain.shift_reports import ShiftReportValidationError

from .dto import (
    CreateShiftReportCommand,
    IdempotencyKey,
    ImportShiftReportCommand,
    ShiftReportIdempotency,
)

# Same alphabet and length as the notification bulk key.
_KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,128}")


def shift_report_idempotency(
    operation: str,
    key: IdempotencyKey | None,
    commands: Sequence[CreateShiftReportCommand | ImportShiftReportCommand],
) -> ShiftReportIdempotency | None:
    if key is None:
        return None
    if not _KEY_PATTERN.fullmatch(key.value):
        raise ShiftReportValidationError(
            "Idempotency-Key must be 1 to 128 characters of A-Z, a-z, 0-9, '.', '_', ':', '-'"
        )
    scoped = sha256(f"{operation}\n{key.principal}\n{key.value}".encode()).hexdigest()
    request = json.dumps(
        [_fingerprint(command) for command in commands], default=str, sort_keys=True
    )
    return ShiftReportIdempotency(scoped, sha256(request.encode()).hexdigest())


def _fingerprint(command: CreateShiftReportCommand | ImportShiftReportCommand) -> dict:
    data = asdict(command)
    # Empty lists hash as before they existed: retries across the release still match.
    for field in ("allowances", "excluded_allowances"):
        if field in data and not data[field]:
            del data[field]
    return data
