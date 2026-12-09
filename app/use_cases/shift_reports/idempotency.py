"""Operation-level idempotency for shift report creation."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import asdict
from hashlib import sha256

from app.domain.shift_reports import ShiftReportValidationError

from .dto import CreateShiftReportCommand, IdempotencyKey, ShiftReportIdempotency

# Same alphabet and length as the notification bulk key.
_KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,128}")


def shift_report_idempotency(
    operation: str,
    key: IdempotencyKey | None,
    commands: Sequence[CreateShiftReportCommand],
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


def _fingerprint(command: CreateShiftReportCommand) -> dict:
    data = asdict(command)
    # No allowances hashes as before OK-161: retries across the release still match.
    if not data["allowances"]:
        del data["allowances"]
    return data
