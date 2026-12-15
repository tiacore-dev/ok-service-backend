"""OK-184: compact catalog references (`*_info`) in list and view responses."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import event


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _by(items, key, value):
    return next(item for item in items if item[key] == value)


@pytest.fixture
def world(db_session, seed_user, seed_project, seed_shift_report):
    """Nested and missing categories, units and project-work links; the
    referenced material sits behind 1000 newer catalog rows."""
    from app.database.models import (
        Acceptances,
        MaterialCategories,
        Materials,
        MeasurementUnits,
        ProjectMaterials,
        ProjectWorks,
        ShiftReportDetails,
        ShiftReportMaterials,
        WorkAcceptanceRelations,
        WorkCategories,
        WorkMaterialRelations,
        Works,
    )

    user = UUID(seed_user["user_id"])
    project = UUID(seed_project["project_id"])
    unit = MeasurementUnits(name="ok184-unit")
    w_root = WorkCategories(work_category_id=uuid4(), name="W root", created_by=user)
    m_root = MaterialCategories(
        material_category_id=uuid4(), name="M root", created_by=user
    )
    db_session.add_all([unit, w_root, m_root])
    db_session.flush()
    w_child = WorkCategories(
        work_category_id=uuid4(),
        name="W child",
        created_by=user,
        parent_id=w_root.work_category_id,
    )
    m_child = MaterialCategories(
        material_category_id=uuid4(),
        name="M child",
        created_by=user,
        parent_id=m_root.material_category_id,
    )
    db_session.add_all([w_child, m_child])
    db_session.flush()

    work_a = Works(
        work_id=uuid4(), name="Catalog work A", category=w_child.work_category_id,
        measurement_unit=unit.measurement_unit_id, created_by=user,
    )
    work_b = Works(work_id=uuid4(), name="Catalog work B", created_by=user)
    db_session.add_all(
        Materials(
            material_id=uuid4(), name=f"Filler {i}", created_at=10_000 + i,
            created_by=user,
        )
        for i in range(1000)
    )
    mat_a = Materials(
        material_id=uuid4(), name="Catalog cable", created_at=1, created_by=user,
        category_id=m_child.material_category_id,
        measurement_unit=unit.measurement_unit_id,
    )
    mat_b = Materials(
        material_id=uuid4(), name="Old pipe", created_at=2, deleted=True,
        created_by=user,
    )
    db_session.add_all([work_a, work_b, mat_a, mat_b])
    db_session.flush()

    pw_a = ProjectWorks(
        project_work_id=uuid4(), project_work_name="Spec work A", work=work_a.work_id,
        project=project, quantity=10, summ=0, created_by=user,
    )
    pw_b = ProjectWorks(
        project_work_id=uuid4(), project_work_name=None, work=work_b.work_id,
        project=project, quantity=3, summ=0, created_by=user,
    )
    db_session.add_all([pw_a, pw_b])
    db_session.flush()
    pm_a = ProjectMaterials(
        project_material_id=uuid4(), project_material_name="Spec cable",
        project=project, material=mat_a.material_id, quantity=7,
        project_work=pw_a.project_work_id, created_by=user,
    )
    pm_b = ProjectMaterials(
        project_material_id=uuid4(), project=project, material=mat_b.material_id,
        quantity=4, created_by=user,
    )
    detail = ShiftReportDetails(
        shift_report_detail_id=uuid4(),
        shift_report=UUID(seed_shift_report["shift_report_id"]),
        project_work=pw_a.project_work_id, work=work_a.work_id,
        quantity=2, summ=0, created_by=user,
    )
    acceptance = Acceptances(id=uuid4(), date=20261201, project_id=project)
    db_session.add_all([pm_a, pm_b, detail, acceptance])
    db_session.flush()
    srm = ShiftReportMaterials(
        shift_report_material_id=uuid4(),
        shift_report=UUID(seed_shift_report["shift_report_id"]),
        project_material=pm_a.project_material_id, quantity=1.5,
        shift_report_detail=detail.shift_report_detail_id, created_by=user,
    )
    wmr = WorkMaterialRelations(
        work_material_relation_id=uuid4(), work=work_a.work_id,
        material=mat_a.material_id, quantity=0.5, created_by=user,
    )
    war = WorkAcceptanceRelations(
        id=uuid4(), acceptance_id=acceptance.id, work_id=work_a.work_id, quantity=1
    )
    db_session.add_all([srm, wmr, war])
    db_session.commit()

    unit_ref = {"id": str(unit.measurement_unit_id), "name": "ok184-unit"}
    return {
        "project": str(project),
        "shift_report": seed_shift_report["shift_report_id"],
        "acceptance": str(acceptance.id),
        "work_a": str(work_a.work_id),
        "work_b": str(work_b.work_id),
        "mat_a": str(mat_a.material_id),
        "mat_b": str(mat_b.material_id),
        "pw_a": str(pw_a.project_work_id),
        "pw_b": str(pw_b.project_work_id),
        "pm_a": str(pm_a.project_material_id),
        "pm_b": str(pm_b.project_material_id),
        "detail": str(detail.shift_report_detail_id),
        "srm": str(srm.shift_report_material_id),
        "wmr": str(wmr.work_material_relation_id),
        "war": str(war.id),
        "work_a_info": {
            "id": str(work_a.work_id),
            "name": "Catalog work A",
            "measurement_unit": unit_ref,
            "category_path": [
                {"id": str(w_root.work_category_id), "name": "W root"},
                {"id": str(w_child.work_category_id), "name": "W child"},
            ],
        },
        "work_b_info": {
            "id": str(work_b.work_id),
            "name": "Catalog work B",
            "measurement_unit": None,
            "category_path": [],
        },
        "mat_a_info": {
            "id": str(mat_a.material_id),
            "name": "Catalog cable",
            "measurement_unit": unit_ref,
            "category_path": [
                {"id": str(m_root.material_category_id), "name": "M root"},
                {"id": str(m_child.material_category_id), "name": "M child"},
            ],
        },
    }


def test_project_works_add_work_info(client, jwt_token, world):
    response = client.get(
        "/project_works/all", query_string={"project": world["project"]},
        headers=_h(jwt_token),
    )
    assert response.status_code == 200
    items = response.json["project_works"]
    row_a = _by(items, "project_work_id", world["pw_a"])
    assert row_a["work"] == world["work_a"]
    assert row_a["project_work_name"] == "Spec work A"
    assert row_a["quantity"] == 10.0
    assert row_a["work_info"] == world["work_a_info"]
    assert _by(items, "project_work_id", world["pw_b"])["work_info"] == world["work_b_info"]

    view = client.get(f"/project_works/{world['pw_a']}/view", headers=_h(jwt_token))
    assert view.json["project_work"]["work_info"] == world["work_a_info"]


def test_project_materials_add_material_and_project_work_info(
    client, jwt_token, world
):
    catalog_page = client.get(
        "/materials/all", query_string={"limit": 1000}, headers=_h(jwt_token)
    ).json
    assert catalog_page["total"] > 1000
    assert world["mat_a"] not in {item["material_id"] for item in catalog_page["materials"]}

    response = client.get(
        "/project_materials/all", query_string={"project": world["project"]},
        headers=_h(jwt_token),
    )
    assert response.status_code == 200
    items = response.json["project_materials"]
    row_a = _by(items, "project_material_id", world["pm_a"])
    assert row_a["material"] == world["mat_a"]
    assert row_a["material_name"] == "Catalog cable"
    assert row_a["measurement_unit"] == "ok184-unit"
    assert row_a["project_material_name"] == "Spec cable"
    assert row_a["project_work"] == world["pw_a"]
    assert row_a["quantity"] == 7.0
    assert row_a["material_info"] == world["mat_a_info"]
    assert row_a["project_work_info"] == {
        "project_work_id": world["pw_a"],
        "project_work_name": "Spec work A",
        "work": world["work_a"],
        "work_info": world["work_a_info"],
    }

    # Soft-deleted catalog material keeps its historical reference; no link -> null.
    row_b = _by(items, "project_material_id", world["pm_b"])
    assert row_b["project_work"] is None and row_b["project_work_info"] is None
    assert row_b["material_info"] == {
        "id": world["mat_b"], "name": "Old pipe",
        "measurement_unit": None, "category_path": [],
    }

    view = client.get(
        f"/project_materials/{world['pm_a']}/view", headers=_h(jwt_token)
    )
    assert view.json["project_material"]["material_info"] == world["mat_a_info"]
    assert view.json["project_material"]["project_work_info"]["work"] == world["work_a"]


def test_catalog_rename_does_not_touch_specification_names(
    client, jwt_token, db_session, world
):
    from app.database.models import Materials, Works

    db_session.get(Materials, UUID(world["mat_a"])).name = "Renamed cable"
    db_session.get(Works, UUID(world["work_a"])).name = "Renamed work"
    db_session.commit()

    row = _by(
        client.get(
            "/project_materials/all", query_string={"project": world["project"]},
            headers=_h(jwt_token),
        ).json["project_materials"],
        "project_material_id", world["pm_a"],
    )
    assert row["project_material_name"] == "Spec cable"
    assert row["material_info"]["name"] == "Renamed cable"
    assert row["project_work_info"]["project_work_name"] == "Spec work A"
    assert row["project_work_info"]["work_info"]["name"] == "Renamed work"


def test_work_material_relations_add_both_infos(client, jwt_token, world):
    response = client.get(
        "/work_material_relations/all", query_string={"work": world["work_a"]},
        headers=_h(jwt_token),
    )
    assert response.status_code == 200
    row = _by(
        response.json["work_material_relations"],
        "work_material_relation_id", world["wmr"],
    )
    assert (row["work"], row["material"], row["quantity"]) == (
        world["work_a"], world["mat_a"], 0.5
    )
    assert row["work_info"] == world["work_a_info"]
    assert row["material_info"] == world["mat_a_info"]

    view = client.get(
        f"/work_material_relations/{world['wmr']}/view", headers=_h(jwt_token)
    )
    assert view.json["work_material_relation"]["material_info"] == world["mat_a_info"]


def test_shift_report_details_add_work_info(client, jwt_token, world):
    response = client.get(
        "/shift_report_details/all",
        query_string={"shift_report": world["shift_report"], "with_stat": "true"},
        headers=_h(jwt_token),
    )
    assert response.status_code == 200
    row = _by(
        response.json["shift_report_details"], "shift_report_detail_id", world["detail"]
    )
    assert row["work"] == world["work_a"]
    assert row["project_work"]["project_work_id"] == world["pw_a"]
    assert row["project_work"]["name"] == "Spec work A"
    assert row["project_work"]["acceptance_status"] in {"not_checked", "partial", "accepted"}
    assert row["work_info"] == world["work_a_info"]

    by_reports = client.post(
        "/shift_report_details/all-by-reports",
        json={"shift_report_ids": [world["shift_report"]]},
        headers=_h(jwt_token),
    )
    assert by_reports.json["shift_report_details"][0]["work_info"] == world["work_a_info"]
    view = client.get(f"/shift_report_details/{world['detail']}/view", headers=_h(jwt_token))
    assert view.json["shift_report_detail"]["work_info"] == world["work_a_info"]


def test_shift_report_materials_add_project_material_info(client, jwt_token, world):
    response = client.get(
        "/shift_report_materials/all",
        query_string={"shift_report": world["shift_report"]},
        headers=_h(jwt_token),
    )
    assert response.status_code == 200
    row = _by(
        response.json["shift_report_materials"], "shift_report_material_id", world["srm"]
    )
    assert row["project_material"] == world["pm_a"]
    assert row["quantity"] == 1.5  # actual consumption, unchanged
    assert row["shift_report_detail"] == world["detail"]
    assert row["project_material_info"] == {
        "project_material_id": world["pm_a"],
        "project_material_name": "Spec cable",
        "material": world["mat_a"],
        "planned_quantity": 7.0,
        "project_work": world["pw_a"],
        "material_info": world["mat_a_info"],
    }

    view = client.get(f"/shift_report_materials/{world['srm']}/view", headers=_h(jwt_token))
    assert view.json["shift_report_material"]["project_material_info"]["material"] == (
        world["mat_a"]
    )


def test_work_acceptance_relations_add_work_info(client, jwt_token, world):
    response = client.get(
        "/work-acceptance-relations/all",
        query_string={"acceptance_id": world["acceptance"]},
        headers=_h(jwt_token),
    )
    assert response.status_code == 200
    (row,) = response.json["work_acceptance_relations"]
    assert row == {
        "id": world["war"],
        "acceptance_id": world["acceptance"],
        "work_id": world["work_a"],
        "quantity": 1.0,
        "work_info": world["work_a_info"],
    }
    view = client.get(f"/work-acceptance-relations/{world['war']}/view", headers=_h(jwt_token))
    assert view.json["work_acceptance_relation"]["work_info"] == world["work_a_info"]


def test_pagination_order_and_filters_are_kept(client, jwt_token, world):
    def page(offset):
        return client.get(
            "/project_materials/all",
            query_string={
                "project": world["project"], "sort_by": "quantity",
                "sort_order": "asc", "limit": 1, "offset": offset,
            },
            headers=_h(jwt_token),
        ).json["project_materials"]

    first, second = page(0), page(1)
    assert [item["project_material_id"] for item in first + second] == [
        world["pm_b"], world["pm_a"]
    ]
    assert second[0]["material_info"] == world["mat_a_info"]

    filtered = client.get(
        "/project_works/all",
        query_string={"project": world["project"], "work": world["work_b"]},
        headers=_h(jwt_token),
    ).json["project_works"]
    assert [item["project_work_id"] for item in filtered] == [world["pw_b"]]


def test_enrichment_query_count_does_not_grow_with_rows(
    client, jwt_token, db_session, world, seed_user
):
    from app.database.models import (
        MaterialCategories,
        Materials,
        ProjectMaterials,
        ProjectWorks,
        WorkCategories,
        Works,
    )

    engine = db_session.get_bind()

    def count():
        statements = []

        def record(*args):
            statements.append(args[2])

        event.listen(engine, "before_cursor_execute", record)
        try:
            response = client.get(
                "/project_materials/all", query_string={"project": world["project"]},
                headers=_h(jwt_token),
            )
            assert response.status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", record)
        return len(statements), len(response.json["project_materials"])

    baseline, rows = count()
    user = UUID(seed_user["user_id"])
    for i in range(5):
        w_cat = WorkCategories(work_category_id=uuid4(), name=f"wc{i}", created_by=user)
        m_cat = MaterialCategories(
            material_category_id=uuid4(), name=f"mc{i}", created_by=user
        )
        work = Works(work_id=uuid4(), name=f"w{i}", created_by=user,
                     category=w_cat.work_category_id)
        material = Materials(material_id=uuid4(), name=f"m{i}", created_by=user,
                             category_id=m_cat.material_category_id)
        project_work = ProjectWorks(
            project_work_id=uuid4(), work=work.work_id,
            project=UUID(world["project"]), quantity=1, summ=0, created_by=user,
        )
        db_session.add_all([w_cat, m_cat])
        db_session.flush()
        db_session.add_all([work, material])
        db_session.flush()
        db_session.add(project_work)
        db_session.flush()
        db_session.add(
            ProjectMaterials(
                project_material_id=uuid4(), project=UUID(world["project"]),
                material=material.material_id, quantity=1,
                project_work=project_work.project_work_id, created_by=user,
            )
        )
    db_session.commit()

    grown, more_rows = count()
    assert more_rows == rows + 5
    assert grown == baseline


def _api_key(db_session, *permission_descriptions):
    from app.database.models import ApiKeys, KeyPermissionTypeRelations, PermissionTypes
    from app.domain.api_keys import hash_api_key
    from app.utils.api_key_permissions import set_api_key_permissions

    set_api_key_permissions()
    raw = str(uuid4())
    key = ApiKeys(api_key_id=uuid4(), name=f"ok184-{raw}", api_key_hashed=hash_api_key(raw))
    db_session.add(key)
    for description in permission_descriptions:
        permission = (
            db_session.query(PermissionTypes).filter_by(description=description).one()
        )
        db_session.add(
            KeyPermissionTypeRelations(
                api_key_id=key.api_key_id,
                permission_type_id=permission.permission_type_id,
            )
        )
    db_session.commit()
    return {"API-Key": raw}


def test_api_key_sees_only_references_it_may_read(
    client, db_session, seed_admin, world
):
    headers = _api_key(db_session, "GET /project_materials/all")
    query = {"project": world["project"]}

    row = _by(
        client.get("/project_materials/all", query_string=query, headers=headers)
        .json["project_materials"],
        "project_material_id", world["pm_a"],
    )
    # Existing fields are unchanged; references outside the key's permissions are null.
    assert row["material"] == world["mat_a"]
    assert row["material_name"] == "Catalog cable"
    assert row["project_work"] == world["pw_a"]
    assert row["material_info"] is None
    assert row["project_work_info"] is None

    headers = _api_key(
        db_session, "GET /project_materials/all", "GET /materials/all",
        "GET /project_works/all",
    )
    row = _by(
        client.get("/project_materials/all", query_string=query, headers=headers)
        .json["project_materials"],
        "project_material_id", world["pm_a"],
    )
    assert row["material_info"] == world["mat_a_info"]
    assert row["project_work_info"]["project_work_name"] == "Spec work A"
    assert row["project_work_info"]["work_info"] is None  # no GET /works/all


def test_swagger_documents_reference_models(client):
    definitions = client.get("/swagger.json").json["definitions"]
    for name in ("WorkInfo", "MaterialInfo", "ProjectWorkInfo", "ProjectMaterialInfo"):
        assert name in definitions
    assert "work_info" in definitions["ProjectWork"]["properties"]
    assert {"material_info", "project_work_info"} <= set(
        definitions["ProjectMaterial"]["properties"]
    )
    assert {"work_info", "material_info"} <= set(
        definitions["WorkMaterialRelation"]["properties"]
    )
    assert "work_info" in definitions["ShiftReportDetails"]["properties"]
    assert "project_material_info" in definitions["ShiftReportMaterial"]["properties"]
    assert "work_info" in definitions["WorkAcceptanceRelation"]["properties"]
