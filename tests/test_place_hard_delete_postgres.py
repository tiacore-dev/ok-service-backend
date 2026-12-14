"""OK-132: hard delete of a place with dependent rows returns 409, keeps data
and leaves the API usable. Runs against TEST_DATABASE_URL (PostgreSQL)."""

from uuid import UUID, uuid4

import pytest

from app.database.models import (
    Attachments,
    PlaceAttachments,
    Places,
    ProjectPlaceRelations,
    ShiftPlaceRelations,
)


@pytest.fixture
def headers(jwt_token_admin):
    return {"Authorization": f"Bearer {jwt_token_admin}"}


@pytest.fixture
def make_place(db_session, seed_object):
    def make():
        place = Places(place_id=uuid4(), object_id=UUID(seed_object["object_id"]), name="P")
        db_session.add(place)
        db_session.commit()
        return place.place_id

    return make


def _hard_delete(client, headers, place_id):
    return client.delete(f"/places/{place_id}/delete/hard", headers=headers)


def _counts(db_session, place_id):
    db_session.expire_all()
    return [
        db_session.query(model).filter(model.place_id == place_id).count()
        for model in (Places, ProjectPlaceRelations, ShiftPlaceRelations, PlaceAttachments)
    ]


def test_unreferenced_place_is_hard_deleted(client, headers, make_place, db_session):
    place_id = make_place()

    response = _hard_delete(client, headers, place_id)

    assert response.status_code == 200
    assert _counts(db_session, place_id) == [0, 0, 0, 0]


def _link_project(db_session, place_id, seed_project, seed_shift_report, seed_user):
    db_session.add(
        ProjectPlaceRelations(project_id=UUID(seed_project["project_id"]), place_id=place_id)
    )


def _link_shift(db_session, place_id, seed_project, seed_shift_report, seed_user):
    db_session.add(
        ShiftPlaceRelations(
            shift_report_id=UUID(seed_shift_report["shift_report_id"]), place_id=place_id
        )
    )


def _link_attachment(db_session, place_id, seed_project, seed_shift_report, seed_user):
    attachment = Attachments(
        attachment_id=uuid4(),
        name="a.txt",
        s3_key=f"test/{uuid4()}",
        file_size=1,
        checksum="0" * 64,
        meta={},
        created_by=seed_user["user_id"],
    )
    db_session.add(attachment)
    db_session.flush()
    db_session.add(PlaceAttachments(place_id=place_id, attachment_id=attachment.attachment_id))


@pytest.mark.parametrize("link", [_link_project, _link_shift, _link_attachment])
def test_referenced_place_hard_delete_returns_409_and_keeps_data(
    client, headers, make_place, db_session, seed_project, seed_shift_report, seed_user, link
):
    place_id = make_place()
    link(db_session, place_id, seed_project, seed_shift_report, seed_user)
    db_session.commit()
    before = _counts(db_session, place_id)

    response = _hard_delete(client, headers, place_id)

    assert response.status_code == 409
    assert "dependent" in response.json["msg"]
    assert _counts(db_session, place_id) == before
    # the failed delete must not poison later requests
    assert client.get(f"/places/{place_id}/view", headers=headers).status_code == 200
    other_id = make_place()
    assert _hard_delete(client, headers, other_id).status_code == 200
