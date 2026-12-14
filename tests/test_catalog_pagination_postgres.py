"""OK-174: server-side pagination, search and category filter for catalogs."""

from uuid import UUID, uuid4

import pytest

CATALOGS = {
    "materials": {
        "url": "/materials/all",
        "key": "materials",
        "id": "material_id",
        "category_param": "category_id",
    },
    "works": {
        "url": "/works/all",
        "key": "works",
        "id": "work_id",
        "category_param": "category",
    },
}


def _seed_catalog(db_session, kind, user_id):
    """Category A: 12 active "Pipe" rows with equal name and created_at,
    1 soft-deleted row. Outside A: 15 "Other" rows and 1 "Needle pipe" last."""
    from app.database.models import MaterialCategories, Materials, WorkCategories, Works

    creator = UUID(user_id)
    if kind == "materials":
        category = MaterialCategories(
            material_category_id=uuid4(), name="Cat A", created_by=creator
        )
        category_id = category.material_category_id
        model, id_field, category_field = Materials, "material_id", "category_id"
    else:
        category = WorkCategories(
            work_category_id=uuid4(), name="Cat A", created_by=creator
        )
        category_id = category.work_category_id
        model, id_field, category_field = Works, "work_id", "category"

    def make(name, created_at, *, in_category, deleted=False):
        return model(
            **{
                id_field: uuid4(),
                category_field: category_id if in_category else None,
            },
            name=name,
            created_by=creator,
            created_at=created_at,
            deleted=deleted,
        )

    db_session.add(category)
    db_session.flush()
    in_category = [make("Pipe", 1000, in_category=True) for _ in range(12)]
    deleted = make("Pipe", 1000, in_category=True, deleted=True)
    others = [make(f"Other {i:02}", 2000 + i, in_category=False) for i in range(15)]
    needle = make("Needle pipe", 9000, in_category=False)
    db_session.add_all([*in_category, deleted, *others, needle])
    db_session.commit()
    id_attr = CATALOGS[kind]["id"]
    return {
        "category_id": str(category_id),
        "category_ids": {str(getattr(item, id_attr)) for item in in_category},
        "deleted_id": str(getattr(deleted, id_attr)),
        "needle_id": str(getattr(needle, id_attr)),
    }


def _get(client, jwt_token, kind, **params):
    response = client.get(
        CATALOGS[kind]["url"],
        query_string=params,
        headers={"Authorization": f"Bearer {jwt_token}"},
    )
    return response


def _ids(response, kind):
    spec = CATALOGS[kind]
    return [item[spec["id"]] for item in response.json[spec["key"]]]


@pytest.fixture(params=list(CATALOGS))
def catalog(request, db_session, seed_user):
    return request.param, _seed_catalog(db_session, request.param, seed_user["user_id"])


def test_category_pages_have_no_gaps_or_duplicates(client, jwt_token, catalog):
    kind, seeded = catalog
    filters = {CATALOGS[kind]["category_param"]: seeded["category_id"], "deleted": "false"}

    first = _get(client, jwt_token, kind, limit=10, **filters)
    second = _get(client, jwt_token, kind, limit=10, offset=10, **filters)

    assert first.status_code == 200 and second.status_code == 200
    assert first.json["total"] == second.json["total"] == 12
    first_ids, second_ids = _ids(first, kind), _ids(second, kind)
    assert len(first_ids) == 10 and len(second_ids) == 2
    assert not set(first_ids) & set(second_ids)
    assert set(first_ids) | set(second_ids) == seeded["category_ids"]


@pytest.mark.parametrize("sort_by", ["created_at", "name"])
def test_equal_sort_values_keep_stable_order(client, jwt_token, catalog, sort_by):
    kind, seeded = catalog
    filters = {
        CATALOGS[kind]["category_param"]: seeded["category_id"],
        "deleted": "false",
        "sort_by": sort_by,
    }

    full = _ids(_get(client, jwt_token, kind, **filters), kind)
    paged = [
        *_ids(_get(client, jwt_token, kind, limit=5, **filters), kind),
        *_ids(_get(client, jwt_token, kind, limit=5, offset=5, **filters), kind),
        *_ids(_get(client, jwt_token, kind, limit=5, offset=10, **filters), kind),
    ]

    assert paged == full
    assert full == _ids(_get(client, jwt_token, kind, **filters), kind)


def test_search_finds_record_outside_first_page(client, jwt_token, catalog):
    kind, seeded = catalog

    order = {"sort_by": "name", "sort_order": "desc"}
    first_page = _ids(_get(client, jwt_token, kind, limit=5, **order), kind)
    assert seeded["needle_id"] not in first_page

    response = _get(client, jwt_token, kind, name="NEEDLE", limit=5, **order)

    assert response.status_code == 200
    assert response.json["total"] == 1
    assert _ids(response, kind) == [seeded["needle_id"]]


def test_search_by_uuid_shaped_name_is_substring_search(
    client, jwt_token, db_session, seed_user
):
    from app.database.models import Materials, Works

    name = "Кабель ВВГнг-LS 3x2.5 медный 100 м.x"
    assert len(name) == 36
    creator = UUID(seed_user["user_id"])
    db_session.add_all(
        [
            Materials(material_id=uuid4(), name=f"{name} (бухта)", created_by=creator),
            Works(work_id=uuid4(), name=f"{name} (монтаж)", created_by=creator),
        ]
    )
    db_session.commit()

    for kind in CATALOGS:
        response = _get(client, jwt_token, kind, name=name)

        assert response.status_code == 200
        assert response.json["total"] == 1


def test_category_search_and_pagination_combine(client, jwt_token, catalog):
    kind, seeded = catalog
    filters = {CATALOGS[kind]["category_param"]: seeded["category_id"], "name": "pipe"}

    response = _get(client, jwt_token, kind, limit=10, offset=10, **filters)

    # "Needle pipe" is outside the category; the deleted "Pipe" is inside it.
    assert response.json["total"] == 13
    assert len(_ids(response, kind)) == 3
    assert seeded["needle_id"] not in _ids(response, kind)


def test_deleted_filter_is_preserved(client, jwt_token, catalog):
    kind, seeded = catalog
    category = {CATALOGS[kind]["category_param"]: seeded["category_id"]}

    active = _get(client, jwt_token, kind, deleted="false", **category)
    removed = _get(client, jwt_token, kind, deleted="true", **category)
    both = _get(client, jwt_token, kind, **category)

    assert seeded["deleted_id"] not in _ids(active, kind)
    assert _ids(removed, kind) == [seeded["deleted_id"]]
    assert removed.json["total"] == 1
    assert both.json["total"] == 13


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"offset": -1}, {"limit": "abc"}, {"category_id": "nope"}],
)
@pytest.mark.parametrize("kind", list(CATALOGS))
def test_invalid_pagination_parameters_return_400(client, jwt_token, kind, params):
    if "category_id" in params:
        params = {CATALOGS[kind]["category_param"]: params["category_id"]}

    response = _get(client, jwt_token, kind, **params)

    assert response.status_code == 400


def test_unpaginated_request_still_returns_full_list(client, jwt_token, catalog):
    kind, _ = catalog

    response = _get(client, jwt_token, kind)

    assert response.status_code == 200
    assert response.json["msg"] in {"Materials found successfully", "Works found successfully"}
    assert len(_ids(response, kind)) == response.json["total"] == 29


def test_project_material_has_catalog_name_beyond_first_1000(
    client, jwt_token, db_session, seed_user, seed_project
):
    from app.database.models import Materials, ProjectMaterials

    creator = UUID(seed_user["user_id"])
    # Oldest material: last under the default created_at desc catalog order.
    target = Materials(
        material_id=uuid4(), name="Catalog Cable", created_by=creator, created_at=1
    )
    archived = Materials(
        material_id=uuid4(),
        name="Old Catalog Pipe",
        created_by=creator,
        created_at=2,
        deleted=True,
    )
    filler = [
        Materials(material_id=uuid4(), name=f"Filler {i}", created_by=creator, created_at=10 + i)
        for i in range(1000)
    ]
    db_session.add_all([target, archived, *filler])
    db_session.flush()
    project_id = UUID(seed_project["project_id"])
    rows = [
        ProjectMaterials(
            project_material_id=uuid4(),
            project_material_name="Кабель по спецификации",
            project=project_id,
            material=target.material_id,
            quantity=3,
            price=10,
            created_by=creator,
        ),
        ProjectMaterials(
            project_material_id=uuid4(),
            project_material_name=None,
            project=project_id,
            material=archived.material_id,
            quantity=1,
            created_by=creator,
        ),
    ]
    db_session.add_all(rows)
    db_session.commit()
    target_id, archived_id = str(target.material_id), str(archived.material_id)
    row_id = str(rows[0].project_material_id)
    headers = {"Authorization": f"Bearer {jwt_token}"}

    catalog_page = client.get("/materials/all", headers=headers).json
    assert target_id not in {m["material_id"] for m in catalog_page["materials"]}

    response = client.get(
        "/project_materials/all", query_string={"project": str(project_id)}, headers=headers
    )

    assert response.status_code == 200
    by_material = {item["material"]: item for item in response.json["project_materials"]}
    cable = by_material[target_id]
    assert cable["material_name"] == "Catalog Cable"
    assert cable["project_material_name"] == "Кабель по спецификации"
    assert cable["project_material_id"] == row_id
    assert cable["quantity"] == 3.0 and cable["price"] == 10.0
    assert {"project", "summ", "project_work", "created_by", "created_at"} <= cable.keys()
    # Soft-deleted catalog records keep resolving: the reference is historical.
    old = by_material[archived_id]
    assert old["material_name"] == "Old Catalog Pipe"
    assert old["project_material_name"] is None

    view = client.get(
        f"/project_materials/{row_id}/view", headers=headers
    )
    assert view.json["project_material"]["material_name"] == "Catalog Cable"


# OK-188: literal "null" selects rows without a category.
def test_null_category_returns_only_uncategorized(client, jwt_token, catalog):
    kind, seeded = catalog
    null_filter = {CATALOGS[kind]["category_param"]: "null"}

    response = _get(client, jwt_token, kind, **null_filter)

    assert response.status_code == 200
    # 15 "Other" + "Needle pipe"; all 13 category A rows are excluded.
    assert response.json["total"] == 16
    ids = set(_ids(response, kind))
    assert len(ids) == 16
    assert not ids & (seeded["category_ids"] | {seeded["deleted_id"]})
    assert seeded["needle_id"] in ids


def test_null_category_pages_have_correct_total(client, jwt_token, catalog):
    kind, _ = catalog
    null_filter = {CATALOGS[kind]["category_param"]: "null", "deleted": "false"}

    first = _get(client, jwt_token, kind, limit=10, **null_filter)
    second = _get(client, jwt_token, kind, limit=10, offset=10, **null_filter)
    full = _get(client, jwt_token, kind, **null_filter)

    assert first.json["total"] == second.json["total"] == 16
    assert len(_ids(first, kind)) == 10 and len(_ids(second, kind)) == 6
    assert _ids(first, kind) + _ids(second, kind) == _ids(full, kind)


def test_null_category_combines_with_search_and_deleted(client, jwt_token, catalog):
    kind, seeded = catalog
    param = CATALOGS[kind]["category_param"]

    search = _get(client, jwt_token, kind, name="pipe", **{param: "null"})
    removed = _get(client, jwt_token, kind, deleted="true", **{param: "null"})

    assert search.json["total"] == 1
    assert _ids(search, kind) == [seeded["needle_id"]]
    assert removed.status_code == 200 and removed.json["total"] == 0


def test_category_states_omitted_uuid_null(client, jwt_token, catalog):
    kind, seeded = catalog
    param = CATALOGS[kind]["category_param"]

    omitted = _get(client, jwt_token, kind)
    by_uuid = _get(client, jwt_token, kind, **{param: seeded["category_id"]})
    by_null = _get(client, jwt_token, kind, **{param: "null"})

    assert omitted.json["total"] == 29
    assert by_uuid.json["total"] == 13
    assert by_null.json["total"] == 16


@pytest.mark.parametrize("value", ["NULL", "None", "", "nul", "null "])
@pytest.mark.parametrize("kind", list(CATALOGS))
def test_invalid_category_value_returns_400(client, jwt_token, kind, value):
    response = _get(client, jwt_token, kind, **{CATALOGS[kind]["category_param"]: value})

    assert response.status_code == 400
