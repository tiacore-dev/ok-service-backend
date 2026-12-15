"""Shift-level allowances (OK-161/162 refactor) on real PostgreSQL.

Lines hold base earnings; percentage and fixed allowances are shift money in
their snapshots. Legacy night_shift/extreme_conditions stay inside the lines.
"""

import threading
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from app.database.managers.projects_managers import ProjectsManager
from app.database.models import (
    Projects,
    ShiftReportDetails,
    ShiftReports,
)
from tests import test_allowances_postgres as ok161
from tests.test_allowances_postgres import (
    auth,
    create,
    payroll,
    shift_payload,
    snapshots,
    summ,
)

add_allowance = ok161.add_allowance
work_line = ok161.work_line

D = Decimal


def sign(client, token, shift_id):
    assert client.patch(f"/shift_reports/{shift_id}/sign", headers=auth(token)).status_code == 200


def line_ids(db_session, shift_id):
    db_session.expire_all()
    return sorted(
        str(row.shift_report_detail_id)
        for row in db_session.query(ShiftReportDetails).filter_by(shift_report=UUID(shift_id))
    )


# Calculation


def test_task_example_lines_keep_base_and_allowances_are_shift_money(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    b = add_allowance("B", value=20)
    c = add_allowance("C", "fixed", 300)
    lines = [dict(work_line, quantity=6), dict(work_line, quantity=4)]  # 600 + 400
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, details=lines, allowances=[a, b, c])).json["shift_report_id"]

    assert sorted(summ(db_session, shift_id)) == [D("400.00"), D("600.00")]
    assert [amount for *_, amount in snapshots(db_session, shift_id)] == [D("250.00"), D("200.00"), D("300.00")]
    listed = client.get("/shift_reports/all", headers=auth(jwt_token_admin)).json["shift_reports"][0]
    assert (
        listed["shift_report_details_sum"], listed["shift_report_allowances_percentage_sum"],
        listed["shift_report_allowances_fixed_sum"], listed["shift_report_allowances_sum"],
        listed["shift_report_payroll_sum"],
    ) == (1000.0, 450.0, 300.0, 750.0, 1750.0)


def test_negative_allowances_and_fractional_quantities_round_per_allowance(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("Плюс", value="12.345678")
    b = add_allowance("Минус", value=-7.5)
    f = add_allowance("Штраф", "fixed", -100.55)
    lines = [dict(work_line, quantity=0.33), dict(work_line, quantity=1.07)]  # 33.00 + 107.00
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, details=lines, allowances=[a, b, f])).json["shift_report_id"]
    # base 140.00: +17.28 (17.2839...), -10.50, -100.55
    assert sorted(summ(db_session, shift_id)) == [D("33.00"), D("107.00")]
    assert snapshots(db_session, shift_id) == [
        ("Минус", "percentage", D("-7.5"), D("-10.50")),
        ("Плюс", "percentage", D("12.345678"), D("17.28")),
        ("Штраф", "fixed", D("-100.55"), D("-100.55")),
    ]
    assert payroll(db_session, shift_id) == D("46.23")


def test_line_changes_reprice_percentages_from_stored_rates(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=25)
    f = add_allowance("F", "fixed", 500)
    headers = auth(jwt_token_admin)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a, f])).json["shift_report_id"]
    client.patch(f"/allowances/{a}/edit", json={"value": 90}, headers=headers)  # catalog only

    (detail_id,) = line_ids(db_session, shift_id)
    assert client.patch(f"/shift_report_details/{detail_id}/edit", json={"quantity": 4}, headers=headers).status_code == 200
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("100.00")), ("F", "fixed", D("500"), D("500.00"))]
    assert payroll(db_session, shift_id) == D("1000.00")  # 400 + 100 + 500

    added = client.post("/shift_report_details/add", json={**work_line, "shift_report": shift_id, "quantity": 6}, headers=headers)
    assert added.status_code == 200, added.json
    assert payroll(db_session, shift_id) == D("1750.00")  # 1000 + 250 + 500

    for line in line_ids(db_session, shift_id):
        assert client.delete(f"/shift_report_details/{line}/delete/hard", headers=headers).status_code == 200
    # No lines: percentage amount is 0 and fixed does not count either.
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("0.00")), ("F", "fixed", D("500"), D("500.00"))]
    assert payroll(db_session, shift_id) == D(0)
    view = client.get("/shift_reports/all", headers=headers).json["shift_reports"][0]
    assert (view["shift_report_allowances_sum"], view["shift_report_payroll_sum"]) == (0, 0)


# Legacy flags


def test_switch_from_night_flag_to_percentage_prices_from_new_base(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    a = add_allowance("A", value=10)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, night_shift=True)).json["shift_report_id"]
    assert summ(db_session, shift_id) == [D("1250.00")]

    response = client.patch(f"/shift_reports/{shift_id}/edit", json={"night_shift": False, "allowances": [a]}, headers=auth(jwt_token_admin))
    assert response.status_code == 200, response.json
    # 10% of the repriced base 1000, not of the night-priced 1250.
    assert summ(db_session, shift_id) == [D("1000.00")]
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("10"), D("100.00"))]
    assert payroll(db_session, shift_id) == D("1100.00")


def test_legacy_night_shift_is_unchanged_and_has_no_allowance_money(client, jwt_token_admin, db_session, seed_user, seed_project, work_line):
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, night_shift=True)).json["shift_report_id"]
    listed = client.get("/shift_reports/all", headers=auth(jwt_token_admin)).json["shift_reports"][0]
    assert summ(db_session, shift_id) == [D("1250.00")]
    assert (listed["shift_report_allowances_sum"], listed["shift_report_payroll_sum"]) == (0, 1250.0)


# Aggregation


@pytest.fixture
def leader_project(db_session, seed_project, seed_leader):
    project = db_session.get(Projects, UUID(seed_project["project_id"]))
    project.project_leader = UUID(seed_leader["user_id"])
    db_session.commit()
    return UUID(seed_project["project_id"])


def ms(day, month=12):
    return int(datetime(2026, month, day, 12, tzinfo=ZoneInfo("Asia/Novosibirsk")).timestamp() * 1000)


def test_same_shifts_give_the_same_payroll_in_every_report(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_leader, seed_project, work_line, leader_project):
    from app.adapters.template_generation.data_repository import (
        MarshmallowDocumentDataSerializer,
        SQLAlchemyDocumentDataRepository,
    )
    from app.domain.templates import TemplateTypes
    from app.use_cases.template_generation.build_data import BuildDocumentData
    from app.use_cases.template_generation.dto import GenerationParameters

    a = add_allowance("A", value=25)
    b = add_allowance("B", value=-10)
    f = add_allowance("F", "fixed", 300)
    headers = auth(jwt_token_admin)
    two_lines = [work_line, dict(work_line, quantity=5)]  # 1000 + 500
    s1 = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, date=ms(2), details=two_lines, allowances=[a, b, f])).json["shift_report_id"]
    s2 = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, date=ms(3), allowances=[f])).json["shift_report_id"]
    unsigned = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, date=ms(4), allowances=[a])).json["shift_report_id"]
    deleted = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, date=ms(5), allowances=[f])).json["shift_report_id"]
    for shift_id in (s1, s2, deleted):
        sign(client, jwt_token_admin, shift_id)
    db_session.query(ShiftReports).filter_by(shift_report_id=UUID(deleted)).update({"deleted": True})
    db_session.commit()

    # s1: 1500 + 375 - 150 + 300 = 2025; s2: 1000 + 300 = 1300.
    expected = D("3325.00")
    views = [client.get(f"/shift_reports/{shift}/view", headers=headers).json["shift_report"] for shift in (s1, s2, unsigned)]
    assert [view["shift_report_payroll_sum"] for view in views] == [2025.0, 1300.0, 0]
    assert sum(D(str(view["shift_report_payroll_sum"])) for view in views) == expected

    project_stats = client.get(f"/projects/{leader_project}/get-stat", headers=headers).json["payroll"]
    assert project_stats == {
        "shift_report_payroll_base_summ": 2500.0,
        "shift_report_allowances_percentage_summ": 225.0,
        "shift_report_allowances_fixed_summ": 600.0,
        "shift_report_allowances_summ": 825.0,
        "shift_report_payroll_summ": float(expected),
    }
    object_total = ProjectsManager().get_all_objects_stats()["total"]
    leader_total = ProjectsManager().get_project_leader_stats(UUID(seed_leader["user_id"]))["total"]
    for total in (object_total, leader_total):
        assert total["shift_report_payroll_summ"] == float(expected)
        # Work-level stats still count only the lines of planned works.
        assert total["shift_report_details_summ"] == 2500.0

    monthly = ProjectsManager().get_all_project_leaders_fact_stats(project_leader_ids=[UUID(seed_leader["user_id"])])
    month = monthly["total"]["2026-12"]
    assert (
        month["shift_report_details_summ"], month["shift_report_allowances_percentage_summ"],
        month["shift_report_allowances_fixed_summ"], month["shift_report_allowances_summ"],
        month["shift_report_payroll_summ"],
    ) == (2500.0, 225.0, 600.0, 825.0, float(expected))
    by_month = ProjectsManager().get_all_project_leaders_fact_stats(
        project_leader_ids=[UUID(seed_leader["user_id"])], date_from=ms(3), date_to=ms(31)
    )
    assert by_month["total"]["2026-12"]["shift_report_payroll_summ"] == 1300.0  # s2 only

    builder = BuildDocumentData(SQLAlchemyDocumentDataRepository(), MarshmallowDocumentDataSerializer())
    sheet = builder.execute(
        TemplateTypes.PAYROLL,
        GenerationParameters(user=UUID(seed_user["user_id"]), date_from=datetime(2026, 12, 1).date(), date_to=datetime(2026, 12, 31).date()),
    )
    assert sheet["total_payroll_sum"] == float(expected)
    progress = builder.execute(TemplateTypes.WORK_PROGRESS, GenerationParameters())
    assert progress["total"]["shift_report_payroll_summ"] == float(expected)


# Concurrency


def test_concurrent_line_writes_reprice_consistently(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line):
    from app.database.managers.shift_reports_managers import ShiftReportsDetailsManager

    a = add_allowance("A", value=10)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    errors = []

    def add():
        try:
            ShiftReportsDetailsManager().add_shift_report_deatails(
                created_by=seed_user["user_id"], shift_report=shift_id,
                work=work_line["work"], project_work=work_line["project_work"], quantity=10,
            )
        except Exception as error:  # noqa: BLE001 - surfaced by the assert below
            errors.append(error)

    threads = [threading.Thread(target=add) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    assert sum(summ(db_session, shift_id), D(0)) == D("5000.00")
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("10"), D("500.00"))]


def test_failed_line_edit_rolls_back_lines_and_amounts(client, jwt_token_admin, db_session, add_allowance, seed_user, seed_project, work_line, monkeypatch):
    a = add_allowance("A", value=25)
    shift_id = create(client, jwt_token_admin, shift_payload(seed_user, seed_project, work_line, allowances=[a])).json["shift_report_id"]
    (detail_id,) = line_ids(db_session, shift_id)

    def boom(*_args, **_kwargs):
        raise RuntimeError("fail after reprice")

    from app.database.managers import shift_reports_managers

    monkeypatch.setattr(shift_reports_managers.ShiftReportsDetailsManager, "_sync_shift_report_materials", boom)
    with pytest.raises(RuntimeError):
        shift_reports_managers.ShiftReportsDetailsManager().update_shift_report_details(UUID(detail_id), quantity=2)
    assert summ(db_session, shift_id) == [D("1000.00")]
    assert snapshots(db_session, shift_id) == [("A", "percentage", D("25"), D("250.00"))]

