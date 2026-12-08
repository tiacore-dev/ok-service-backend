"""OK-164: material category tree and material category assignment (real PostgreSQL)."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text

from app.database.models import (
    ApiKeys,
    KeyPermissionTypeRelations,
    MaterialCategories,
    Materials,
    PermissionTypes,
    ProjectMaterials,
)
from app.domain.api_keys import hash_api_key
from app.domain.material_categories import (
    MaterialCategory,
    MaterialCategoryHierarchyError,
    MaterialCategoryValidationError,
    ensure_valid_parent,
)
from app.utils.api_key_permissions import set_api_key_permissions


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def add_category(client, token, name, parent_id=None):
    body = {"name": name}
    if parent_id is not None:
        body["parent_id"] = parent_id
    response = client.post("/material_categories/add", json=body, headers=_h(token))
    assert response.status_code == 200, response.json
    return response.json["material_category_id"]


def edit_category(client, token, category_id, body):
    return client.patch(
        f"/material_categories/{category_id}/edit", json=body, headers=_h(token)
    )


def view_category(client, token, category_id):
    response = client.get(f"/material_categories/{category_id}/view", headers=_h(token))
    assert response.status_code == 200, response.json
    return response.json["material_category"]


def add_material(client, token, name, **extra):
    response = client.post(
        "/materials/add", json={"name": name, **extra}, headers=_h(token)
    )
    assert response.status_code == 200, response.json
    return response.json["material_id"]


def edit_material(client, token, material_id, body):
    return client.patch(f"/materials/{material_id}/edit", json=body, headers=_h(token))


def view_material(client, token, material_id):
    response = client.get(f"/materials/{material_id}/view", headers=_h(token))
    assert response.status_code == 200, response.json
    return response.json["material"]


def path_names(material):
    return [item["name"] for item in material["category_path"]]


def delete_category(client, token, category_id, mode):
    if mode == "hard":
        return client.delete(
            f"/material_categories/{category_id}/delete/hard", headers=_h(token)
        )
    return client.patch(f"/material_categories/{category_id}/delete/soft", headers=_h(token))


# --- domain ------------------------------------------------------------------


@pytest.mark.parametrize(
    "parent_is_self,parent_deleted,lineage_has_category,error",
    [
        (True, False, False, MaterialCategoryHierarchyError),
        (False, None, False, MaterialCategoryValidationError),
        (False, True, False, MaterialCategoryValidationError),
        (False, False, True, MaterialCategoryHierarchyError),
        (False, False, False, None),
    ],
)
def test_ensure_valid_parent(parent_is_self, parent_deleted, lineage_has_category, error):
    category_id, parent_id = uuid4(), uuid4()
    if parent_is_self:
        parent_id = category_id
    lineage = [parent_id, uuid4()] + ([category_id] if lineage_has_category else [])
    if error is None:
        ensure_valid_parent(category_id, parent_id, parent_deleted, lineage)
        return
    with pytest.raises(error):
        ensure_valid_parent(category_id, parent_id, parent_deleted, lineage)


@pytest.mark.parametrize("name", ["", "   "])
def test_entity_rejects_blank_name(name):
    with pytest.raises(MaterialCategoryValidationError):
        MaterialCategory(
            material_category_id=uuid4(), name=name, created_by=uuid4(), created_at=1
        )


# --- category CRUD and hierarchy ------------------------------------------------


def test_four_level_hierarchy_root_and_children(client, jwt_token):
    root = add_category(client, jwt_token, " Root ")
    a = add_category(client, jwt_token, "A", root)
    b = add_category(client, jwt_token, "B", a)
    c = add_category(client, jwt_token, "C", b)

    assert view_category(client, jwt_token, root)["parent_id"] is None
    assert view_category(client, jwt_token, root)["name"] == "Root"
    assert view_category(client, jwt_token, c)["parent_id"] == b

    response = client.get("/material_categories/all", headers=_h(jwt_token))
    assert response.status_code == 200
    parents = {
        item["material_category_id"]: item["parent_id"]
        for item in response.json["material_categories"]
    }
    assert parents == {root: None, a: root, b: a, c: b}


@pytest.mark.parametrize("parent", ["missing", "deleted", "not-a-uuid"])
def test_create_rejects_invalid_parent(client, jwt_token, db_session, parent):
    if parent == "missing":
        parent_id = str(uuid4())
    elif parent == "deleted":
        parent_id = add_category(client, jwt_token, "Gone")
        assert delete_category(client, jwt_token, parent_id, "soft").status_code == 200
    else:
        parent_id = parent
    response = client.post(
        "/material_categories/add",
        json={"name": "Child", "parent_id": parent_id},
        headers=_h(jwt_token),
    )
    assert response.status_code == 400
    assert db_session.query(MaterialCategories).filter_by(name="Child").count() == 0


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "   "}, {"name": None}])
def test_create_rejects_invalid_name(client, jwt_token, body):
    response = client.post("/material_categories/add", json=body, headers=_h(jwt_token))
    assert response.status_code == 400


def test_edit_validation(client, jwt_token):
    category = add_category(client, jwt_token, "Root")
    assert edit_category(client, jwt_token, category, {}).status_code == 400
    assert edit_category(client, jwt_token, category, {"name": ""}).status_code == 400
    assert edit_category(client, jwt_token, category, {"name": "  "}).status_code == 400
    assert edit_category(client, jwt_token, "bad", {"name": "X"}).status_code == 400
    assert edit_category(client, jwt_token, str(uuid4()), {"name": "X"}).status_code == 404
    assert (
        edit_category(client, jwt_token, category, {"parent_id": "bad"}).status_code == 400
    )


def test_rename_keeps_parent_and_updates_material_path(client, jwt_token):
    root = add_category(client, jwt_token, "Root")
    leaf = add_category(client, jwt_token, "Leaf", root)
    material = add_material(client, jwt_token, "Brick", category_id=leaf)

    response = edit_category(client, jwt_token, root, {"name": "Renamed"})

    assert response.status_code == 200
    assert view_category(client, jwt_token, leaf)["parent_id"] == root
    assert path_names(view_material(client, jwt_token, material)) == ["Renamed", "Leaf"]


def test_branch_move_with_only_parent_id_updates_descendant_paths(client, jwt_token):
    root1 = add_category(client, jwt_token, "Root1")
    root2 = add_category(client, jwt_token, "Root2")
    a = add_category(client, jwt_token, "A", root1)
    b = add_category(client, jwt_token, "B", a)
    in_a = add_material(client, jwt_token, "In A", category_id=a)
    in_b = add_material(client, jwt_token, "In B", category_id=b)

    assert edit_category(client, jwt_token, a, {"parent_id": root2}).status_code == 200

    assert view_category(client, jwt_token, a)["name"] == "A"
    assert path_names(view_material(client, jwt_token, in_a)) == ["Root2", "A"]
    material_b = view_material(client, jwt_token, in_b)
    assert material_b["category_path"] == [
        {"id": root2, "name": "Root2"},
        {"id": a, "name": "A"},
        {"id": b, "name": "B"},
    ]


def test_explicit_null_moves_to_root(client, jwt_token):
    root = add_category(client, jwt_token, "Root")
    child = add_category(client, jwt_token, "Child", root)
    material = add_material(client, jwt_token, "Sand", category_id=child)

    assert edit_category(client, jwt_token, child, {"parent_id": None}).status_code == 200

    assert view_category(client, jwt_token, child)["parent_id"] is None
    assert path_names(view_material(client, jwt_token, material)) == ["Child"]


def test_self_and_descendant_parent_rejected(client, jwt_token):
    a = add_category(client, jwt_token, "A")
    b = add_category(client, jwt_token, "B", a)
    c = add_category(client, jwt_token, "C", b)

    assert edit_category(client, jwt_token, a, {"parent_id": a}).status_code == 400
    assert edit_category(client, jwt_token, a, {"parent_id": b}).status_code == 400
    response = edit_category(client, jwt_token, a, {"parent_id": c})
    assert response.status_code == 400
    assert "circular" in response.json["msg"]
    assert view_category(client, jwt_token, a)["parent_id"] is None


@pytest.mark.parametrize("parent", ["missing", "deleted"])
def test_move_under_missing_or_deleted_parent_rejected(client, jwt_token, parent):
    category = add_category(client, jwt_token, "Child")
    if parent == "missing":
        parent_id = str(uuid4())
    else:
        parent_id = add_category(client, jwt_token, "Gone")
        assert delete_category(client, jwt_token, parent_id, "soft").status_code == 200

    assert edit_category(client, jwt_token, category, {"parent_id": parent_id}).status_code == 400
    assert view_category(client, jwt_token, category)["parent_id"] is None


def test_queries_terminate_on_corrupted_cycle(client, jwt_token, db_session):
    a = add_category(client, jwt_token, "A")
    b = add_category(client, jwt_token, "B", a)
    material = add_material(client, jwt_token, "Looped", category_id=b)
    db_session.execute(
        text("UPDATE material_categories SET parent_id = :b WHERE material_category_id = :a"),
        {"a": a, "b": b},
    )
    db_session.commit()

    assert len(view_material(client, jwt_token, material)["category_path"]) == 2
    other = add_category(client, jwt_token, "Other")
    assert edit_category(client, jwt_token, other, {"parent_id": a}).status_code == 200
    assert edit_category(client, jwt_token, a, {"parent_id": other}).status_code == 400


# --- deletion ---------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["hard", "soft"])
def test_delete_rejects_children_and_materials_until_moved(client, jwt_token, db_session, mode):
    target = add_category(client, jwt_token, "Target")
    elsewhere = add_category(client, jwt_token, "Elsewhere")
    child = add_category(client, jwt_token, "Child", target)
    material = add_material(client, jwt_token, "Pipe", category_id=target)
    # Soft-deleted records still reference the category, so they still block.
    assert client.patch(f"/materials/{material}/delete/soft", headers=_h(jwt_token)).status_code == 200

    response = delete_category(client, jwt_token, target, mode)
    assert response.status_code == 409
    assert "child categories and materials" in response.json["msg"]

    assert edit_category(client, jwt_token, child, {"parent_id": elsewhere}).status_code == 200
    response = delete_category(client, jwt_token, target, mode)
    assert response.status_code == 409
    assert "materials" in response.json["msg"]

    assert edit_material(client, jwt_token, material, {"category_id": elsewhere}).status_code == 200
    assert delete_category(client, jwt_token, target, mode).status_code == 200

    db_session.expire_all()
    record = db_session.get(MaterialCategories, UUID(target))
    assert (record is None) if mode == "hard" else record.deleted
    assert db_session.get(Materials, UUID(material)).category_id == UUID(elsewhere)
    assert db_session.get(MaterialCategories, UUID(child)).parent_id == UUID(elsewhere)


@pytest.mark.parametrize("mode", ["hard", "soft"])
def test_delete_unknown_and_invalid(client, jwt_token, mode):
    assert delete_category(client, jwt_token, str(uuid4()), mode).status_code == 404
    assert delete_category(client, jwt_token, "bad", mode).status_code == 400


# --- materials ----------------------------------------------------------------------


def test_existing_uncategorized_material(client, jwt_token, seed_material):
    material = view_material(client, jwt_token, seed_material["material_id"])
    assert material["category_id"] is None
    assert material["category_path"] == []
    listed = client.get("/materials/all", headers=_h(jwt_token)).json["materials"]
    assert listed[0]["category_id"] is None and listed[0]["category_path"] == []


@pytest.mark.parametrize("category", ["missing", "deleted", "not-a-uuid"])
def test_material_assignment_rejects_invalid_category(
    client, jwt_token, seed_material, category
):
    if category == "missing":
        category_id = str(uuid4())
    elif category == "deleted":
        category_id = add_category(client, jwt_token, "Gone")
        assert delete_category(client, jwt_token, category_id, "soft").status_code == 200
    else:
        category_id = category

    create = client.post(
        "/materials/add", json={"name": "X", "category_id": category_id}, headers=_h(jwt_token)
    )
    edit = edit_material(client, jwt_token, seed_material["material_id"], {"category_id": category_id})

    assert create.status_code == 400
    assert edit.status_code == 400
    assert view_material(client, jwt_token, seed_material["material_id"])["category_id"] is None


def test_assign_move_unassign_preserves_material_and_relations(
    client, jwt_token, db_session, seed_project_material
):
    material_id = seed_project_material["material"]
    before = view_material(client, jwt_token, material_id)
    root = add_category(client, jwt_token, "Root")
    leaf = add_category(client, jwt_token, "Leaf", root)

    assert edit_material(client, jwt_token, material_id, {"category_id": leaf}).status_code == 200
    assigned = view_material(client, jwt_token, material_id)
    assert assigned["category_id"] == leaf
    assert path_names(assigned) == ["Root", "Leaf"]

    # Omitted category_id keeps the assignment.
    assert edit_material(client, jwt_token, material_id, {"name": "Renamed"}).status_code == 200
    assert view_material(client, jwt_token, material_id)["category_id"] == leaf

    assert edit_material(client, jwt_token, material_id, {"category_id": root}).status_code == 200
    assert path_names(view_material(client, jwt_token, material_id)) == ["Root"]

    # Explicit null removes it.
    assert edit_material(client, jwt_token, material_id, {"category_id": None}).status_code == 200
    after = view_material(client, jwt_token, material_id)
    assert after["category_id"] is None and after["category_path"] == []
    assert after["material_id"] == before["material_id"]
    assert after["measurement_unit"] == before["measurement_unit"]
    assert after["created_at"] == before["created_at"]
    db_session.expire_all()
    relation = db_session.get(
        ProjectMaterials, UUID(seed_project_material["project_material_id"])
    )
    assert str(relation.material) == material_id
    assert float(relation.quantity) == 2.5


def test_create_material_in_category_at_any_level(client, jwt_token, seed_measurement_units):
    unit = seed_measurement_units["м"]["measurement_unit_id"]
    root = add_category(client, jwt_token, "Root")
    mid = add_category(client, jwt_token, "Mid", root)
    leaf = add_category(client, jwt_token, "Leaf", mid)

    for category, expected in ((root, ["Root"]), (mid, ["Root", "Mid"]), (leaf, ["Root", "Mid", "Leaf"])):
        material_id = add_material(client, jwt_token, f"M-{expected[-1]}", category_id=category, measurement_unit=unit)
        material = view_material(client, jwt_token, material_id)
        assert path_names(material) == expected
        assert material["measurement_unit"]["measurement_unit_id"] == unit


def test_list_search_filter_and_pagination(client, jwt_token):
    root = add_category(client, jwt_token, "Root")
    leaf = add_category(client, jwt_token, "Leaf", root)
    for index in range(3):
        add_material(client, jwt_token, f"Cable {index}", category_id=leaf)
    add_material(client, jwt_token, "Cable root", category_id=root)
    add_material(client, jwt_token, "Cable none")

    def listed(**params):
        response = client.get("/materials/all", query_string=params, headers=_h(jwt_token))
        assert response.status_code == 200, response.json
        return response.json["materials"]

    searched = listed(name="cable 1")
    assert [item["name"] for item in searched] == ["Cable 1"]
    assert path_names(searched[0]) == ["Root", "Leaf"]

    in_leaf = listed(category_id=leaf, sort_by="name", sort_order="asc")
    assert [item["name"] for item in in_leaf] == ["Cable 0", "Cable 1", "Cable 2"]
    assert [item["name"] for item in listed(category_id=root)] == ["Cable root"]

    page = listed(category_id=leaf, sort_by="name", sort_order="asc", offset=1, limit=1)
    assert [item["name"] for item in page] == ["Cable 1"]
    assert len(listed()) == 5
    assert client.get(
        "/materials/all", query_string={"category_id": "bad"}, headers=_h(jwt_token)
    ).status_code == 400


def test_list_resolves_paths_without_n_plus_one(client, jwt_token, db_session):
    def count_list_queries():
        statements = []
        engine = db_session.get_bind()

        def record(*args):
            statements.append(args[2])

        event.listen(engine, "before_cursor_execute", record)
        try:
            assert client.get("/materials/all", headers=_h(jwt_token)).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", record)
        return len(statements)

    parent = add_category(client, jwt_token, "L0")
    add_material(client, jwt_token, "M0", category_id=parent)
    baseline = count_list_queries()
    for level in range(1, 6):
        parent = add_category(client, jwt_token, f"L{level}", parent)
        add_material(client, jwt_token, f"M{level}", category_id=parent)

    assert count_list_queries() == baseline


# --- authorization ------------------------------------------------------------------


def test_non_admin_can_read_but_not_modify(client, jwt_token, jwt_token_user, seed_material):
    category = add_category(client, jwt_token, "Root")
    headers = _h(jwt_token_user)

    assert client.post("/material_categories/add", json={"name": "X"}, headers=headers).status_code == 403
    assert client.patch(f"/material_categories/{category}/edit", json={"name": "X"}, headers=headers).status_code == 403
    assert client.patch(f"/material_categories/{category}/delete/soft", headers=headers).status_code == 403
    assert client.delete(f"/material_categories/{category}/delete/hard", headers=headers).status_code == 403
    assert client.patch(
        f"/materials/{seed_material['material_id']}/edit", json={"category_id": category}, headers=headers
    ).status_code == 403
    assert client.get(f"/material_categories/{category}/view", headers=headers).status_code == 200
    assert client.get("/material_categories/all", headers=headers).status_code == 200
    assert client.get("/material_categories/all").status_code == 401


def test_api_key_requires_its_own_permission_and_bootstrap_grants_nothing(
    client, jwt_token, db_session
):
    set_api_key_permissions()
    raw_key = str(uuid4())
    key_id = uuid4()
    db_session.add(ApiKeys(api_key_id=key_id, name="catalog", api_key_hashed=hash_api_key(raw_key)))
    materials_list = db_session.query(PermissionTypes).filter_by(code="materials-list").one()
    db_session.add(
        KeyPermissionTypeRelations(
            api_key_id=key_id, permission_type_id=materials_list.permission_type_id
        )
    )
    db_session.commit()
    headers = {"API-Key": raw_key}

    # Re-running the bootstrap registers types only; existing keys gain nothing.
    set_api_key_permissions()
    assert db_session.query(KeyPermissionTypeRelations).filter_by(api_key_id=key_id).count() == 1
    assert client.get("/material_categories/all", headers=headers).status_code == 403
    assert client.post("/material_categories/add", json={"name": "K"}, headers=headers).status_code == 403

    for code in ("material-categories-list", "material-categories-create"):
        permission = db_session.query(PermissionTypes).filter_by(code=code).one()
        db_session.add(
            KeyPermissionTypeRelations(
                api_key_id=key_id, permission_type_id=permission.permission_type_id
            )
        )
    db_session.commit()

    assert client.get("/material_categories/all", headers=headers).status_code == 200
    assert client.post("/material_categories/add", json={"name": "K"}, headers=headers).status_code == 200
    assert client.patch(
        f"/material_categories/{uuid4()}/edit", json={"name": "K"}, headers=headers
    ).status_code == 403


# --- swagger --------------------------------------------------------------------------


def test_swagger_documents_categories_and_material_fields(client):
    swagger = client.get("/swagger.json").json
    paths = swagger["paths"]
    for path in (
        "/material_categories/add",
        "/material_categories/all",
        "/material_categories/{material_category_id}/view",
        "/material_categories/{material_category_id}/edit",
        "/material_categories/{material_category_id}/delete/soft",
        "/material_categories/{material_category_id}/delete/hard",
    ):
        assert path in paths
    definitions = swagger["definitions"]
    assert "parent_id" in definitions["MaterialCategory"]["properties"]
    assert set(definitions["MaterialCategoryEdit"]["properties"]) == {"name", "parent_id"}
    material = definitions["Material"]["properties"]
    assert "category_id" in material
    assert material["category_path"]["items"]["$ref"].endswith("MaterialCategoryPathItem")
    assert set(definitions["MaterialCategoryPathItem"]["properties"]) == {"id", "name"}
    assert "category_id" in definitions["MaterialCreate"]["properties"]
    assert "category_id" in definitions["MaterialEdit"]["properties"]
    list_params = {item["name"] for item in paths["/materials/all"]["get"]["parameters"]}
    assert "category_id" in list_params
