"""OK-160: GET /objects/all?project_leader_ids=... against real PostgreSQL."""

from uuid import UUID, uuid4

import pytest


@pytest.fixture
def make_object(db_session, seed_user):
    from app.database.models import Objects

    def _make(name, status="active"):
        obj = Objects(
            object_id=uuid4(),
            name=name,
            status=status,
            created_by=seed_user["user_id"],
            city_id=UUID(seed_user["city"]),
            deleted=False,
        )
        db_session.add(obj)
        db_session.commit()
        return str(obj.object_id)

    return _make


@pytest.fixture
def make_project(db_session, seed_user):
    from app.database.models import Projects

    def _make(object_id, leader_id, deleted=False):
        db_session.add(
            Projects(
                project_id=uuid4(),
                name="Spec",
                object=UUID(object_id),
                project_leader=UUID(leader_id),
                created_by=seed_user["user_id"],
                deleted=deleted,
            )
        )
        db_session.commit()

    return _make


@pytest.fixture
def leaders(seed_leader, seed_other_leader):
    return seed_leader["user_id"], seed_other_leader["user_id"]


def _ids(client, token, query):
    response = client.get(
        f"/objects/all?{query}", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200, response.json
    return [item["object_id"] for item in response.json["objects"]]


def test_each_leader_finds_object_and_both_return_it_once(
    client, jwt_token_admin, make_object, make_project, leaders
):
    leader_a, leader_b = leaders
    shared = make_object("Shared")
    make_project(shared, leader_a)
    make_project(shared, leader_b)
    make_project(shared, leader_a)  # second spec of the same leader
    only_a = make_object("Only A")
    make_project(only_a, leader_a)
    make_object("No specs")

    assert sorted(_ids(client, jwt_token_admin, f"project_leader_ids={leader_a}")) == sorted(
        [shared, only_a]
    )
    assert _ids(client, jwt_token_admin, f"project_leader_ids={leader_b}") == [shared]
    both = _ids(
        client,
        jwt_token_admin,
        f"project_leader_ids={leader_a}&project_leader_ids={leader_b}",
    )
    assert sorted(both) == sorted([shared, only_a])
    comma = _ids(client, jwt_token_admin, f"project_leader_ids={leader_a},{leader_b}")
    assert sorted(comma) == sorted(both)


def test_no_match_returns_empty(client, jwt_token_admin, make_object, make_project, leaders):
    make_project(make_object("A"), leaders[0])
    assert _ids(client, jwt_token_admin, f"project_leader_ids={uuid4()}") == []


def test_deleted_spec_does_not_match(
    client, jwt_token_admin, make_object, make_project, leaders
):
    leader_a, leader_b = leaders
    mixed = make_object("Mixed")
    make_project(mixed, leader_a)
    make_project(mixed, leader_b, deleted=True)
    only_deleted = make_object("Only deleted")
    make_project(only_deleted, leader_b, deleted=True)

    assert _ids(client, jwt_token_admin, f"project_leader_ids={leader_b}") == []
    assert _ids(client, jwt_token_admin, f"project_leader_ids={leader_a}") == [mixed]


def test_combined_with_name_and_status(
    client, jwt_token_admin, make_object, make_project, leaders
):
    leader_a, _ = leaders
    hit = make_object("Bridge North")
    make_project(hit, leader_a)
    make_project(make_object("Bridge South", status="waiting"), leader_a)
    make_project(make_object("Tunnel", status="active"), leader_a)
    make_object("Bridge East")  # name+status match, no spec of leader

    assert _ids(
        client,
        jwt_token_admin,
        f"name=Bridge&status=active&project_leader_ids={leader_a}",
    ) == [hit]


def test_user_role_still_limited_to_active_objects(
    client, jwt_token_user, make_object, make_project, leaders
):
    leader_a, _ = leaders
    active = make_object("Active")
    make_project(active, leader_a)
    make_project(make_object("Waiting", status="waiting"), leader_a)

    assert _ids(client, jwt_token_user, f"project_leader_ids={leader_a}") == [active]


def test_pagination_applies_after_filter(
    client, jwt_token_admin, make_object, make_project, leaders
):
    leader_a, leader_b = leaders
    matching = set()
    for index in range(3):
        object_id = make_object(f"Match {index}")
        make_project(object_id, leader_a)
        make_project(object_id, leader_b)
        matching.add(object_id)
    for index in range(3):
        make_object(f"Other {index}")

    query = f"project_leader_ids={leader_a}&project_leader_ids={leader_b}&sort_by=name&sort_order=asc"
    first = _ids(client, jwt_token_admin, f"{query}&limit=2&offset=0")
    second = _ids(client, jwt_token_admin, f"{query}&limit=2&offset=2")
    assert len(first) == 2 and len(second) == 1
    assert set(first) | set(second) == matching


def test_empty_or_omitted_filter_keeps_old_behaviour(
    client, jwt_token_admin, make_object, make_project, leaders
):
    with_spec = make_object("With spec")
    make_project(with_spec, leaders[0])
    without_spec = make_object("Without spec")

    omitted = _ids(client, jwt_token_admin, "")
    assert {with_spec, without_spec} <= set(omitted)
    assert _ids(client, jwt_token_admin, "project_leader_ids=") == omitted


def test_malformed_uuid_returns_400(client, jwt_token_admin):
    response = client.get(
        "/objects/all?project_leader_ids=not-a-uuid",
        headers={"Authorization": f"Bearer {jwt_token_admin}"},
    )
    assert response.status_code == 400
    assert response.json["msg"] == "badly formed hexadecimal UUID string"
