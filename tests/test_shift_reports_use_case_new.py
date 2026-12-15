from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

import app.use_cases.shift_reports.update_shift_report_time as shift_report_time_module
from app.domain.projects import ProjectStatus
from app.domain.shift_reports import (
    ShiftReport,
    ShiftReportConflictError,
    ShiftReportDetail,
    ShiftReportForbiddenError,
    ShiftReportValidationError,
    calculate_distance_meters,
)
from app.use_cases.shift_reports import (
    CreateShiftReportCommand,
    CreateShiftReportDetailPayload,
    CreateShiftReportDetailUseCase,
    CreateShiftReportUseCase,
    DeleteShiftReportUseCase,
    GetShiftReportUseCase,
    ListShiftReportsUseCase,
    ShiftReportActor,
    ShiftReportListQuery,
    ShiftReportTimeCommand,
    SignShiftReportUseCase,
    SoftDeleteShiftReportUseCase,
    UpdateShiftReportCommand,
    UpdateShiftReportTimeUseCase,
    UpdateShiftReportUseCase,
)


@dataclass
class _FakeRepository:
    current: ShiftReport
    detail_result: ShiftReportDetail | None = None
    created_command: CreateShiftReportCommand | None = None
    listed_filters: dict[str, object] | None = field(default=None, init=False)
    project_ids: list[UUID] = field(default_factory=list)
    signed_by: UUID | None = field(default=None, init=False)
    project_status: ProjectStatus = ProjectStatus.IN_PROGRESS

    def get_project_status(self, project_id):
        return self.project_status

    def get_shift_report(self, shift_report_id):
        return self.current if shift_report_id == self.current.shift_report_id else None

    def update_shift_report(self, command):
        changes = {}
        for field_name in (
            "deleted",
            "short_shift",
            "date_start",
            "date_end",
            "lng_start",
            "ltd_start",
            "lng_end",
            "ltd_end",
            "start_browser_id",
            "finish_browser_id",
        ):
            value = getattr(command, field_name, None)
            if value is not None:
                changes[field_name] = value
        return self.current.with_updates(**changes)

    def sign_shift_report(self, shift_report_id, signed_by):
        self.signed_by = signed_by
        return self.current.with_updates(signed=True)

    def delete_shift_report(self, shift_report_id):
        return shift_report_id == self.current.shift_report_id

    def create_shift_report_detail(self, command) -> ShiftReportDetail:
        assert self.detail_result is not None
        return self.detail_result

    def create_shift_report(self, command):
        if self.project_status is not ProjectStatus.IN_PROGRESS:
            raise ShiftReportConflictError(
                "Shift report can be created only for a project in progress"
            )
        self.created_command = command
        return self.current

    def create_shift_reports(self, commands, idempotency=None):
        return [self.create_shift_report(item).shift_report_id for item in commands]

    def find_created_shift_reports(self, idempotency):
        return None

    def list_shift_reports(self, **filters):
        self.listed_filters = filters
        return 1, [self.current]

    def get_project_ids_by_leader(self, user_id):
        return self.project_ids

    def get_total_sum_by_shift_report(
        self, shift_report_id: UUID, *, include_unsigned: bool = False
    ):
        return 0

    def get_total_sum_by_estimate_for_shift_report(
        self, shift_report_id: UUID, *, include_unsigned: bool = False
    ):
        return 0

    def get_project_stats(self, project_id):
        return {}

    def get_shift_allowances(self, shift_report_ids):
        return {}

    def get_allowance_sums(self, shift_report_ids):
        return {}

    def get_shift_report_detail(self, shift_report_detail_id):
        return None

    def update_shift_report_detail(self, command):
        return None

    def delete_shift_report_detail(self, shift_report_detail_id):
        return False

    def list_shift_report_details(self, **filters):
        return []

    def get_shift_report_performer_category(self, shift_report_id):
        return None

    def get_user_categories(self, user_ids):
        return {}

    def get_unavailable_work_ids(self, work_ids, category):
        return set()


def _report():
    return ShiftReport(
        shift_report_id=uuid4(),
        user=uuid4(),
        date=1,
        date_start=None,
        date_end=None,
        project=uuid4(),
        lng_start=None,
        ltd_start=None,
        lng_end=None,
        ltd_end=None,
        distance_start=None,
        distance_end=None,
        signed=False,
        deleted=False,
        created_by=uuid4(),
        created_at=1,
        night_shift=False,
        extreme_conditions=False,
        number=1,
        leave_id=None,
    )


def _detail(report: ShiftReport) -> ShiftReportDetail:
    return ShiftReportDetail(
        shift_report_detail_id=uuid4(),
        shift_report=report.shift_report_id,
        project_work=None,
        work=uuid4(),
        quantity=Decimal("2.5"),
        summ=Decimal("10.0"),
        created_by=report.created_by,
        created_at=1,
        shift_report_user=report.user,
        shift_report_date=report.date,
        project_work_name=None,
    )


def test_calculate_distance_meters_uses_straight_line_distance():
    distance = calculate_distance_meters(0.0, 0.0, 0.01, 0.0)

    assert distance == pytest.approx(1111.95, rel=1e-4)


def test_update_shift_report_forbids_foreign_user():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportUseCase(repository=repository)
    actor = ShiftReportActor(role="user", user_id=uuid4())

    with pytest.raises(ShiftReportForbiddenError):
        use_case.execute(
            UpdateShiftReportCommand(
                shift_report_id=report.shift_report_id, deleted=True
            ),
            actor,
        )


def test_user_can_view_own_shift_report():
    report = _report()
    repository = _FakeRepository(current=report)

    result = GetShiftReportUseCase(repository).execute(
        report.shift_report_id,
        ShiftReportActor(role="user", user_id=report.user),
    )

    assert result == report


def test_user_cannot_view_foreign_shift_report():
    report = _report()
    repository = _FakeRepository(current=report)

    with pytest.raises(ShiftReportForbiddenError):
        GetShiftReportUseCase(repository).execute(
            report.shift_report_id,
            ShiftReportActor(role="user", user_id=uuid4()),
        )


def test_update_shift_report_rejects_leave_linked_report_for_any_actor():
    report = _report().with_updates(leave_id=uuid4(), deleted=True)
    repository = _FakeRepository(current=report)

    with pytest.raises(
        ShiftReportConflictError,
        match="linked to leave cannot be changed",
    ):
        UpdateShiftReportUseCase(repository=repository).execute(
            UpdateShiftReportCommand(
                shift_report_id=report.shift_report_id,
                comment="must not change",
            ),
            ShiftReportActor(role="admin", user_id=uuid4()),
        )


@pytest.mark.parametrize(
    "use_case_class", [SoftDeleteShiftReportUseCase, DeleteShiftReportUseCase]
)
def test_user_cannot_delete_shift_report(use_case_class):
    report = _report()
    repository = _FakeRepository(current=report)
    actor = ShiftReportActor(role="user", user_id=report.user)

    with pytest.raises(ShiftReportForbiddenError, match="cannot delete"):
        use_case_class(repository=repository).execute(report.shift_report_id, actor)


def test_user_cannot_delete_shift_report_through_edit():
    report = _report()
    repository = _FakeRepository(current=report)
    actor = ShiftReportActor(role="user", user_id=report.user)

    with pytest.raises(ShiftReportForbiddenError, match="cannot delete"):
        UpdateShiftReportUseCase(repository=repository).execute(
            UpdateShiftReportCommand(
                shift_report_id=report.shift_report_id, deleted=True
            ),
            actor,
        )


def test_soft_delete_shift_report_marks_deleted():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())

    updated = use_case.execute(
        UpdateShiftReportCommand(shift_report_id=report.shift_report_id, deleted=True),
        actor,
    )

    assert updated.deleted is True


def test_update_shift_report_sets_audit_user_from_actor():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())
    captured = {}

    def update(command):
        captured["updated_by"] = command.updated_by
        return report

    repository.update_shift_report = update
    use_case.execute(
        UpdateShiftReportCommand(shift_report_id=report.shift_report_id), actor
    )

    assert captured["updated_by"] == actor.user_id


@pytest.mark.parametrize("role", ["admin", "manager", "project-leader"])
@pytest.mark.parametrize("current_value", [False, True])
@pytest.mark.parametrize("short_shift", [False, True, None])
def test_allowed_roles_can_change_short_shift(role, current_value, short_shift):
    report = _report().with_updates(short_shift=current_value)
    repository = _FakeRepository(current=report)

    updated = UpdateShiftReportUseCase(repository=repository).execute(
        UpdateShiftReportCommand(
            shift_report_id=report.shift_report_id, short_shift=short_shift
        ),
        ShiftReportActor(role=role, user_id=uuid4()),
    )

    assert updated.short_shift is (
        current_value if short_shift is None else short_shift
    )


def test_user_cannot_enable_short_shift():
    report = _report()
    repository = _FakeRepository(current=report)

    def unexpected_update(command):
        pytest.fail("Forbidden transition must not reach the repository update")

    repository.update_shift_report = unexpected_update

    with pytest.raises(ShiftReportForbiddenError, match="short_shift"):
        UpdateShiftReportUseCase(repository=repository).execute(
            UpdateShiftReportCommand(
                shift_report_id=report.shift_report_id, short_shift=True
            ),
            ShiftReportActor(role="user", user_id=report.user),
        )


@pytest.mark.parametrize(
    ("current_value", "short_shift"),
    [(False, False), (True, True), (True, False), (False, None), (True, None)],
)
def test_user_can_edit_shift_without_enabling_short_shift(current_value, short_shift):
    report = _report().with_updates(short_shift=current_value)

    updated = UpdateShiftReportUseCase(
        repository=_FakeRepository(current=report)
    ).execute(
        UpdateShiftReportCommand(
            shift_report_id=report.shift_report_id,
            short_shift=short_shift,
            date_start=123,
        ),
        ShiftReportActor(role="user", user_id=report.user),
    )

    assert updated.short_shift is (
        current_value if short_shift is None else short_shift
    )
    assert updated.date_start == 123


@pytest.mark.parametrize("short_shift", [True, False])
@pytest.mark.parametrize("restriction", ["foreign", "signed", "leave", "deleted"])
def test_short_shift_edit_preserves_user_restrictions(short_shift, restriction):
    report = _report().with_updates(
        short_shift=True,
        signed=restriction == "signed",
        leave_id=uuid4() if restriction == "leave" else None,
    )
    actor = ShiftReportActor(
        role="user", user_id=uuid4() if restriction == "foreign" else report.user
    )
    expected_error, message = {
        "foreign": (ShiftReportForbiddenError, "not his shift report"),
        "signed": (ShiftReportForbiddenError, "signed shift report"),
        "leave": (ShiftReportConflictError, "linked to leave"),
        "deleted": (ShiftReportForbiddenError, "cannot delete"),
    }[restriction]

    with pytest.raises(expected_error, match=message):
        UpdateShiftReportUseCase(repository=_FakeRepository(current=report)).execute(
            UpdateShiftReportCommand(
                shift_report_id=report.shift_report_id,
                short_shift=short_shift,
                deleted=restriction == "deleted",
            ),
            actor,
        )


def test_short_shift_defaults_to_false():
    assert _report().short_shift is False


@pytest.mark.parametrize("role", ["admin", "project-leader", "manager"])
def test_sign_shift_report_allows_configured_signer_roles(role):
    report = _report()
    repository = _FakeRepository(current=report)
    actor = ShiftReportActor(role=role, user_id=uuid4())

    updated = SignShiftReportUseCase(repository=repository).execute(
        report.shift_report_id, actor
    )

    assert updated.signed is True
    assert repository.signed_by == actor.user_id


def test_sign_shift_report_forbids_user_role():
    report = _report()
    repository = _FakeRepository(current=report)

    with pytest.raises(ShiftReportForbiddenError, match="cannot sign"):
        SignShiftReportUseCase(repository=repository).execute(
            report.shift_report_id,
            ShiftReportActor(role="user", user_id=uuid4()),
        )


def test_sign_shift_report_rejects_leave_linked_report():
    report = _report().with_updates(leave_id=uuid4())
    repository = _FakeRepository(current=report)

    with pytest.raises(ShiftReportConflictError, match="linked to leave"):
        SignShiftReportUseCase(repository=repository).execute(
            report.shift_report_id,
            ShiftReportActor(role="manager", user_id=uuid4()),
        )


def test_update_shift_report_allows_manual_lifecycle_correction():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())

    updated = use_case.execute(
        UpdateShiftReportCommand(
            shift_report_id=report.shift_report_id,
            date_start=1_800_000_000_000,
            date_end=1_800_000_003_000,
            lng_start=82.9,
            ltd_start=55.0,
            lng_end=82.91,
            ltd_end=55.01,
        ),
        actor,
    )

    assert updated.date_start == 1_800_000_000_000
    assert updated.date_end == 1_800_000_003_000
    assert updated.lng_start == 82.9
    assert updated.ltd_start == 55.0
    assert updated.lng_end == 82.91
    assert updated.ltd_end == 55.01


def test_shift_report_time_use_case_rejects_finish_before_start():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportTimeUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())

    with pytest.raises(Exception, match="has not been started"):
        use_case.finish(
            ShiftReportTimeCommand(
                report.shift_report_id, actor.user_id, 82.9, 55.0, uuid4()
            ),
            actor,
        )


@pytest.mark.parametrize("operation", ["start", "finish"])
def test_shift_report_time_use_case_rejects_leave_linked_report(operation):
    report = _report().with_updates(leave_id=uuid4())
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportTimeUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())
    command = ShiftReportTimeCommand(
        report.shift_report_id, actor.user_id, 82.9, 55.0, uuid4()
    )

    with pytest.raises(
        ShiftReportConflictError,
        match="linked to leave cannot be changed",
    ):
        getattr(use_case, operation)(command, actor)


def test_shift_report_time_use_case_rejects_second_start():
    report = _report().with_updates(date_start=1)
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportTimeUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())

    with pytest.raises(Exception, match="already been started"):
        use_case.start(
            ShiftReportTimeCommand(
                report.shift_report_id, actor.user_id, 82.9, 55.0, uuid4()
            ),
            actor,
        )


def test_shift_report_time_use_case_uses_current_epoch_for_start(monkeypatch):
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportTimeUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())
    expected_timestamp = 1_800_000_000_000

    monkeypatch.setattr(
        shift_report_time_module,
        "utc_epoch_milliseconds",
        lambda: expected_timestamp,
    )

    updated = use_case.start(
        ShiftReportTimeCommand(
            report.shift_report_id, actor.user_id, 82.9, 55.0, uuid4()
        ),
        actor,
    )

    assert updated.date_start == expected_timestamp


def test_shift_report_time_use_case_stores_start_browser_id(monkeypatch):
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportTimeUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())
    browser_id = uuid4()

    monkeypatch.setattr(
        shift_report_time_module,
        "utc_epoch_milliseconds",
        lambda: 1_800_000_000_000,
    )

    updated = use_case.start(
        ShiftReportTimeCommand(
            report.shift_report_id,
            actor.user_id,
            82.9,
            55.0,
            browser_id,
        ),
        actor,
    )

    assert updated.start_browser_id == browser_id
    assert updated.finish_browser_id is None


def test_shift_report_time_use_case_stores_finish_browser_id(monkeypatch):
    report = _report().with_updates(date_start=1_700_000_000_000)
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportTimeUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())
    browser_id = uuid4()

    monkeypatch.setattr(
        shift_report_time_module,
        "utc_epoch_milliseconds",
        lambda: 1_800_000_000_000,
    )

    updated = use_case.finish(
        ShiftReportTimeCommand(
            report.shift_report_id,
            actor.user_id,
            82.9,
            55.0,
            browser_id,
        ),
        actor,
    )

    assert updated.finish_browser_id == browser_id
    assert updated.start_browser_id is None


def test_shift_report_time_use_case_rejects_start_when_end_already_exists():
    report = _report().with_updates(date_end=1)
    repository = _FakeRepository(current=report)
    use_case = UpdateShiftReportTimeUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())

    with pytest.raises(Exception, match="end time"):
        use_case.start(
            ShiftReportTimeCommand(
                report.shift_report_id, actor.user_id, 82.9, 55.0, uuid4()
            ),
            actor,
        )


def test_create_shift_report_detail_calls_repository():
    report = _report()
    repository = _FakeRepository(current=report, detail_result=_detail(report))
    use_case = CreateShiftReportDetailUseCase(repository=repository)
    payload = CreateShiftReportDetailPayload(
        shift_report=report.shift_report_id,
        project_work=None,
        work=uuid4(),
        quantity=Decimal("2.5"),
        created_by=report.created_by,
    )

    assert use_case.execute(payload) is repository.detail_result


def test_create_shift_report_for_user_is_forbidden():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = CreateShiftReportUseCase(repository=repository)
    actor = ShiftReportActor(role="user", user_id=uuid4())
    command = CreateShiftReportCommand(
        user=uuid4(),
        date=1,
        project=uuid4(),
        signed=True,
    )

    with pytest.raises(ShiftReportForbiddenError, match="cannot create"):
        use_case.execute(command, actor)
    assert repository.created_command is None


def test_create_shift_report_for_admin_keeps_payload_user():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = CreateShiftReportUseCase(repository=repository)
    actor = ShiftReportActor(role="admin", user_id=uuid4())
    command = CreateShiftReportCommand(
        user=uuid4(),
        date=1,
        project=uuid4(),
        signed=True,
    )

    use_case.execute(command, actor)

    assert repository.created_command is not None
    assert repository.created_command.user == command.user
    assert repository.created_command.signed is True
    assert repository.created_command.created_by == actor.user_id


def test_create_shift_report_rejects_short_shift_for_non_editor_role():
    report = _report()
    command = CreateShiftReportCommand(
        user=report.user,
        date=report.date,
        project=report.project,
        short_shift=True,
    )

    with pytest.raises(ShiftReportForbiddenError, match="short_shift"):
        CreateShiftReportUseCase(repository=_FakeRepository(current=report)).execute(
            command,
            ShiftReportActor(role="accountant", user_id=uuid4()),
        )


def test_create_shift_report_rejects_project_not_in_progress():
    report = _report()
    repository = _FakeRepository(current=report, project_status=ProjectStatus.PENDING)
    command = CreateShiftReportCommand(user=uuid4(), date=1, project=uuid4())

    with pytest.raises(ShiftReportConflictError, match="in progress"):
        CreateShiftReportUseCase(repository).execute(
            command, ShiftReportActor(role="admin", user_id=uuid4())
        )


def test_list_shift_reports_for_user_forces_own_filter():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = ListShiftReportsUseCase(repository=repository)
    actor = ShiftReportActor(role="user", user_id=uuid4())
    query = ShiftReportListQuery(user=[uuid4()])

    use_case.execute(query, actor)

    assert repository.listed_filters is not None
    assert repository.listed_filters["user"] == [actor.user_id]


def test_list_shift_reports_for_project_leader_without_projects_returns_empty():
    report = _report()
    repository = _FakeRepository(current=report)
    use_case = ListShiftReportsUseCase(repository=repository)
    actor = ShiftReportActor(role="project-leader", user_id=uuid4())
    query = ShiftReportListQuery()

    total, items = use_case.execute(query, actor)

    assert total == 0
    assert items == []
    assert repository.listed_filters is None


def test_list_shift_reports_for_project_leader_forbids_foreign_project():
    report = _report()
    project_id = uuid4()
    repository = _FakeRepository(current=report, project_ids=[uuid4()])
    use_case = ListShiftReportsUseCase(repository=repository)
    actor = ShiftReportActor(role="project-leader", user_id=uuid4())
    query = ShiftReportListQuery(project=[project_id])

    with pytest.raises(ShiftReportForbiddenError):
        use_case.execute(query, actor)


@pytest.mark.parametrize("role", ["admin", "manager", "project-leader"])
def test_bulk_create_deduplicates_users_and_sets_actor(role):
    from unittest.mock import Mock

    from app.use_cases.shift_reports.create_shift_reports import (
        CreateShiftReportsUseCase,
    )

    repository = Mock()
    project = uuid4()
    repository.get_project_ids_by_leader.return_value = [project]
    user_ids = [uuid4(), uuid4()]
    commands = [
        CreateShiftReportCommand(user=user, date=1, project=project)
        for user in user_ids * 2
    ]
    actor = ShiftReportActor(role=role, user_id=uuid4())
    result = CreateShiftReportsUseCase(repository).execute(commands, actor)
    actual = repository.create_shift_reports.call_args.args[0]
    assert [item.user for item in actual] == user_ids
    assert all(item.created_by == actor.user_id for item in actual)
    assert result is repository.create_shift_reports.return_value


@pytest.mark.parametrize("scenario", ["empty", "user", "short_shift", "dates"])
def test_bulk_validation_runs_before_repository(scenario):
    from unittest.mock import Mock

    from app.use_cases.shift_reports.create_shift_reports import (
        CreateShiftReportsUseCase,
    )

    repository = Mock()
    role = (
        "user"
        if scenario == "user"
        else "accountant"
        if scenario == "short_shift"
        else "admin"
    )
    commands = (
        []
        if scenario == "empty"
        else [
            CreateShiftReportCommand(
                user=uuid4(),
                date=1,
                short_shift=True if scenario == "short_shift" else None,
                date_start=10 if scenario == "dates" else None,
                date_end=9 if scenario == "dates" else None,
            )
        ]
    )
    expected = (
        ShiftReportForbiddenError
        if scenario in {"user", "short_shift"}
        else ShiftReportValidationError
    )
    with pytest.raises(expected):
        CreateShiftReportsUseCase(repository).execute(
            commands, ShiftReportActor(role=role, user_id=uuid4())
        )
    repository.create_shift_reports.assert_not_called()
