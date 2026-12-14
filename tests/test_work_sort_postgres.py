"""OK-190: GET /works/all sorts by category name and by the price of a grade."""

from uuid import UUID, uuid4

import pytest


@pytest.fixture
def seeded(db_session, seed_user):
    """Works named "<tag> ..." so a name search isolates them.

    a1, a2 (category "A", equal names), b (category "B"), none (no category),
    deleted (category "A", soft-deleted). Prices by grade:
      grade 1: a1=100, a2=100, b=10, none=missing
      grade 2: a1=5, a2=50, none=20, b=missing (only a deleted price row)
    """
    from app.database.models import WorkCategories, WorkPrices, Works

    creator = UUID(seed_user["user_id"])
    tag = uuid4().hex[:8]
    # Category ids reversed vs names: sorting by id would give a different order.
    id_a, id_b = sorted((uuid4() for _ in range(2)), reverse=True)
    cat_a = WorkCategories(work_category_id=id_a, name=f"{tag} A", created_by=creator)
    cat_b = WorkCategories(work_category_id=id_b, name=f"{tag} B", created_by=creator)
    db_session.add_all([cat_a, cat_b])
    db_session.flush()

    def work(category, *, name="Work", deleted=False):
        return Works(
            work_id=uuid4(),
            name=f"{tag} {name}",
            category=category.work_category_id if category else None,
            created_by=creator,
            deleted=deleted,
        )

    a1, a2 = sorted((work(cat_a) for _ in range(2)), key=lambda w: w.work_id)
    rows = {"a1": a1, "a2": a2, "b": work(cat_b, name="Pipe"), "none": work(None), "deleted": work(cat_a, deleted=True)}
    db_session.add_all(rows.values())
    db_session.flush()

    def price(key, grade, value, deleted=False):
        return WorkPrices(work=rows[key].work_id, category=grade, price=value, created_by=creator, deleted=deleted)

    db_session.add_all([
        price("a1", 1, 100), price("a2", 1, 100), price("b", 1, 10),
        price("a1", 2, 5), price("a2", 2, 50), price("none", 2, 20),
        price("b", 2, 1, deleted=True),
        price("deleted", 1, 1), price("deleted", 2, 1),
    ])
    db_session.commit()
    ids = {key: str(row.work_id) for key, row in rows.items()}
    return tag, str(cat_a.work_category_id), ids


def _get(client, jwt_token, **params):
    response = client.get(
        "/works/all", query_string=params, headers={"Authorization": f"Bearer {jwt_token}"}
    )
    assert response.status_code == 200, response.json
    return response


def _ids(response):
    return [item["work_id"] for item in response.json["works"]]


@pytest.mark.parametrize(
    ("sort_by", "sort_order", "expected"),
    [
        # Equal values keep work_id order (a1 < a2) in both directions.
        ("category", "asc", ["a1", "a2", "b", "none"]),
        ("category", "desc", ["none", "b", "a1", "a2"]),
        ("price1", "asc", ["b", "a1", "a2", "none"]),
        ("price1", "desc", ["none", "a1", "a2", "b"]),
        # Grade 2 orders differently; b's only grade-2 row is deleted, so it is missing.
        ("price2", "asc", ["a1", "none", "a2", "b"]),
        ("price2", "desc", ["b", "a2", "none", "a1"]),
    ],
)
def test_sort_order_with_missing_values_and_id_tiebreak(client, jwt_token, seeded, sort_by, sort_order, expected):
    tag, _, ids = seeded

    response = _get(client, jwt_token, name=tag, deleted="false", sort_by=sort_by, sort_order=sort_order)

    assert _ids(response) == [ids[key] for key in expected]
    assert response.json["total"] == 4  # several price rows per work do not duplicate works


@pytest.mark.parametrize("sort_by", ["category", "price1", "price2"])
@pytest.mark.parametrize("sort_order", ["asc", "desc"])
def test_pages_have_no_gaps_or_duplicates(client, jwt_token, seeded, sort_by, sort_order):
    tag, _, _ = seeded
    params = {"name": tag, "sort_by": sort_by, "sort_order": sort_order}

    full = _ids(_get(client, jwt_token, **params))
    pages = [_get(client, jwt_token, limit=2, offset=offset, **params) for offset in range(0, 6, 2)]

    assert [wid for page in pages for wid in _ids(page)] == full
    assert len(full) == len(set(full)) == 5 and all(page.json["total"] == 5 for page in pages)


def test_filters_and_search_still_apply(client, jwt_token, seeded):
    tag, category_a, ids = seeded

    in_category = _get(client, jwt_token, name=tag, category=category_a, deleted="false", sort_by="price2", sort_order="desc")
    removed = _get(client, jwt_token, name=tag, deleted="true", sort_by="price1")
    search = _get(client, jwt_token, name=f"{tag} pip", sort_by="category")
    uncategorized = _get(client, jwt_token, name=tag, category="null", sort_by="price1")

    assert _ids(in_category) == [ids["a2"], ids["a1"]] and in_category.json["total"] == 2
    assert _ids(removed) == [ids["deleted"]] and removed.json["total"] == 1
    assert _ids(search) == [ids["b"]] and search.json["total"] == 1
    assert _ids(uncategorized) == [ids["none"]] and uncategorized.json["total"] == 1


def test_other_sort_modes_unchanged(client, jwt_token, seeded):
    tag, _, ids = seeded

    response = _get(client, jwt_token, name=tag, deleted="false", sort_by="name", sort_order="desc")

    assert _ids(response)[-1] == ids["b"]  # desc by name: "Pipe" after every "Work"


@pytest.mark.parametrize("sort_by", ["price", "price5", "price-1", "price1;drop"])
def test_invalid_price_sort_key_is_rejected(client, jwt_token, sort_by):
    response = client.get(
        "/works/all", query_string={"sort_by": sort_by}, headers={"Authorization": f"Bearer {jwt_token}"}
    )

    assert response.status_code == 400


# Grade-3 values, listed in expected ASC order; work ids ascend in the same order.
#   unavail      active -1
#   unavail_dup  active 50 and -1 -> -1 (MIN; same as the availability check)
#   zero         active 0
#   dup          active 30 and 7 -> 7 (two active rows for one grade)
#   mixed        active 40, deleted 2 -> 40 (deleted row ignored even if lower)
#   missing      only a deleted -1 -> no value
PRICE_EDGE_ROWS = {
    "unavail": [(-1, False)],
    "unavail_dup": [(50, False), (-1, False)],
    "zero": [(0, False)],
    "dup": [(30, False), (7, False)],
    "mixed": [(40, False), (2, True)],
    "missing": [(-1, True)],
}


@pytest.fixture
def price_edges(db_session, seed_user):
    from app.database.models import WorkPrices, Works

    creator = UUID(seed_user["user_id"])
    tag = uuid4().hex[:8]
    work_ids = sorted(uuid4() for _ in PRICE_EDGE_ROWS)
    ids = dict(zip(PRICE_EDGE_ROWS, work_ids))
    db_session.add_all(Works(work_id=wid, name=f"{tag} Work", created_by=creator) for wid in work_ids)
    db_session.flush()
    db_session.add_all(
        WorkPrices(work=ids[key], category=3, price=value, created_by=creator, deleted=deleted)
        for key, rows in PRICE_EDGE_ROWS.items()
        for value, deleted in rows
    )
    db_session.commit()
    return tag, {key: str(wid) for key, wid in ids.items()}


@pytest.mark.parametrize(
    ("sort_order", "expected"),
    [
        ("asc", ["unavail", "unavail_dup", "zero", "dup", "mixed", "missing"]),
        # -1 stays numeric (lowest); ties still by work_id ascending.
        ("desc", ["missing", "mixed", "dup", "zero", "unavail", "unavail_dup"]),
    ],
)
def test_price_sort_uses_min_active_price(client, jwt_token, price_edges, sort_order, expected):
    tag, ids = price_edges

    response = _get(client, jwt_token, name=tag, sort_by="price3", sort_order=sort_order)

    assert _ids(response) == [ids[key] for key in expected]
    assert response.json["total"] == 6


@pytest.mark.parametrize("sort_order", ["asc", "desc"])
@pytest.mark.parametrize("limit", [1, 4])
def test_price_edge_pages_have_no_gaps_or_duplicates(client, jwt_token, price_edges, sort_order, limit):
    tag, _ = price_edges
    params = {"name": tag, "sort_by": "price3", "sort_order": sort_order}

    full = _ids(_get(client, jwt_token, **params))
    pages = [_get(client, jwt_token, limit=limit, offset=offset, **params) for offset in range(0, 6, limit)]

    assert [wid for page in pages for wid in _ids(page)] == full
    assert len(set(full)) == 6 and all(page.json["total"] == 6 for page in pages)
