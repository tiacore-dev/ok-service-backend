"""OK-155: leave use cases stamp audit fields in Unix milliseconds."""

from uuid import uuid4

import pytest

from app.domain.leaves import AbsenceReason, Leave
from app.use_cases.leaves.create_leave import CreateLeaveUseCase
from app.use_cases.leaves.delete_leave import SoftDeleteLeaveUseCase
from app.use_cases.leaves.dto import CreateLeaveCommand, UpdateLeaveCommand
from app.use_cases.leaves.update_leave import UpdateLeaveUseCase


class _Repository:
    def __init__(self):
        self.saved = None

    def get_open_shift_conflict(self, *_):
        return None

    def has_overlapping_leave(self, *_, **__):
        return False

    def create_leave(self, leave):
        self.saved = leave
        return leave

    def get_leave(self, _):
        return Leave(
            leave_id=uuid4(), start_date=1, end_date=2, reason=AbsenceReason.VACATION,
            user_id=uuid4(), responsible_id=uuid4(), created_by=uuid4(), created_at=1,
        )

    def update_leave(self, leave):
        self.saved = leave
        return leave


def _run(name, **clock):
    repository = _Repository()
    user = uuid4()
    if name == "create":
        CreateLeaveUseCase(repository, **clock).execute(
            CreateLeaveCommand(
                start_date=1, end_date=2, reason=AbsenceReason.VACATION,
                user_id=user, responsible_id=user, created_by=user,
            )
        )
        return repository.saved.created_at
    if name == "update":
        UpdateLeaveUseCase(repository, **clock).execute(
            UpdateLeaveCommand(leave_id=uuid4(), updated_by=user, comment="x")
        )
    else:
        SoftDeleteLeaveUseCase(repository, **clock).execute(uuid4(), user)
    return repository.saved.updated_at


@pytest.mark.parametrize("name", ["create", "update", "soft_delete"])
def test_default_clock_is_milliseconds(name):
    assert _run(name) >= 10**12


@pytest.mark.parametrize("name", ["create", "update", "soft_delete"])
def test_injected_clock_is_used(name):
    assert _run(name, clock=lambda: 42) == 42
