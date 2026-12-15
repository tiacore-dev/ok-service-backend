"""OK-191: GET /materials/all?sort_by=measurement_unit sorts by unit name."""

from uuid import UUID, uuid4

import pytest


@pytest.fixture
def seeded(db_session, seed_user):
    """Category rows: kg x3 (equal unit names), m, box, no unit, deleted box.
    Outside the category: one box material, so filters must exclude it."""
    from app.database.models import MaterialCategories, Materials, MeasurementUnits

    creator = UUID(seed_user["user_id"])
    tag = uuid4().hex[:8]  # unique unit names; shared prefix keeps their order
    # Unit ids reversed vs names: sorting by id would give a different order.
    ids = sorted((uuid4() for _ in range(3)), reverse=True)
    box, kg, m = (
        MeasurementUnits(measurement_unit_id=unit_id, name=f"{tag} {name}", created_by=creator)
        for unit_id, name in zip(ids, ["box", "kg", "m"])
    )
    category = MaterialCategories(material_category_id=uuid4(), name="Units", created_by=creator)
    db_session.add_all([box, kg, m, category])
    db_session.flush()

    def make(unit, *, deleted=False, in_category=True, name="Item"):
        return Materials(
            material_id=uuid4(),
            name=name,
            measurement_unit=unit.measurement_unit_id if unit else None,
            category_id=category.material_category_id if in_category else None,
            created_by=creator,
            deleted=deleted,
        )

    rows = {
        "kg": sorted((make(kg) for _ in range(3)), key=lambda r: r.material_id),
        "m": make(m, name="Pipe"),
        "box": make(box),
        "none": make(None),
        "deleted": make(box, deleted=True),
        "outside": make(box, in_category=False),
    }
    db_session.add_all([*rows["kg"], *(v for k, v in rows.items() if k != "kg")])
    db_session.commit()
    ids = {k: (str(v.material_id) if k != "kg" else [str(r.material_id) for r in v]) for k, v in rows.items()}
    return str(category.material_category_id), ids


def _get(client, jwt_token, **params):
    response = client.get(
        "/materials/all",
        query_string={"sort_by": "measurement_unit", **params},
        headers={"Authorization": f"Bearer {jwt_token}"},
    )
    assert response.status_code == 200
    return response


def _ids(response):
    return [item["material_id"] for item in response.json["materials"]]


def test_ascending_by_unit_name_with_id_tiebreak_and_null_last(client, jwt_token, seeded):
    category_id, ids = seeded

    response = _get(client, jwt_token, category_id=category_id, deleted="false", sort_order="asc")

    assert _ids(response) == [ids["box"], *ids["kg"], ids["m"], ids["none"]]
    assert response.json["total"] == 6


def test_descending_by_unit_name_keeps_id_tiebreak_ascending(client, jwt_token, seeded):
    category_id, ids = seeded

    response = _get(client, jwt_token, category_id=category_id, deleted="false", sort_order="desc")

    # PostgreSQL puts NULL first in DESC; equal names stay in id order.
    assert _ids(response) == [ids["none"], ids["m"], *ids["kg"], ids["box"]]


@pytest.mark.parametrize("sort_order", ["asc", "desc"])
def test_pages_have_no_gaps_or_duplicates(client, jwt_token, seeded, sort_order):
    category_id, _ = seeded
    params = {"category_id": category_id, "sort_order": sort_order}

    full = _ids(_get(client, jwt_token, **params))
    pages = [
        _get(client, jwt_token, limit=2, offset=offset, **params) for offset in range(0, 8, 2)
    ]

    assert [mid for page in pages for mid in _ids(page)] == full
    assert len(full) == 7 and all(page.json["total"] == 7 for page in pages)


def test_filters_and_search_still_apply(client, jwt_token, seeded):
    category_id, ids = seeded

    removed = _get(client, jwt_token, category_id=category_id, deleted="true")
    search = _get(client, jwt_token, category_id=category_id, name="pip")
    everything = _get(client, jwt_token, category_id=category_id)

    assert _ids(removed) == [ids["deleted"]] and removed.json["total"] == 1
    assert _ids(search) == [ids["m"]] and search.json["total"] == 1
    assert ids["outside"] not in _ids(everything)


def test_other_sort_modes_unchanged(client, jwt_token, seeded):
    category_id, ids = seeded

    response = _get(client, jwt_token, category_id=category_id, deleted="false", sort_by="name", sort_order="asc")

    assert _ids(response)[-1] == ids["m"]  # "Pipe" after every "Item"
