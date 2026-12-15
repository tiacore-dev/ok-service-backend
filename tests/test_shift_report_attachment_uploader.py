"""OK-158: shift report attachments expose uploader {id, login, name} and ms timestamp."""

from uuid import UUID, uuid4

import pytest
from flask import Flask
from flask_restx import Api
from sqlalchemy import event

from app.adapters.attachments import SQLAlchemyAttachmentRepository
from app.adapters.attachments.view import list_attachment_view_data
from app.database import db_globals
from app.database.models import (
    Attachments,
    ProjectAttachments,
    ShiftReportAttachments,
    Users,
)
from app.domain.attachments import Attachment
from app.web.attachments import (
    project_attachment_ns,
    routes,
    shift_report_attachment_ns,
)
from tests.conftest import create_session_bound_access_token

UPLOADED_AT_ADMIN = 1_733_600_000_000
UPLOADED_AT_USER = 1_733_600_060_000


class FakeStorage:
    def download_bytes(self, key):
        return b"%PDF-1.7"


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    monkeypatch.setattr(routes, "S3AttachmentStorage", FakeStorage)


def _add_attachment(db_session, relation, uploader_id: str, created_at: int) -> str:
    attachment_id = uuid4()
    db_session.add(
        Attachments(
            attachment_id=attachment_id,
            name=f"{attachment_id}.pdf",
            s3_key=f"ok-service/test/{attachment_id}.pdf",
            file_size=8,
            checksum="checksum",
            meta={"content_type": "application/pdf", "extension": "pdf"},
            created_at=created_at,
            created_by=UUID(uploader_id),
        )
    )
    db_session.flush()
    db_session.add(relation(attachment_id))
    db_session.commit()
    return str(attachment_id)


@pytest.fixture
def two_uploads(db_session, seed_shift_report, seed_user, seed_admin):
    def relation(attachment_id):
        return ShiftReportAttachments(
            shift_report_id=UUID(seed_shift_report["shift_report_id"]),
            attachment_id=attachment_id,
        )

    return {
        "admin": _add_attachment(
            db_session, relation, seed_admin["user_id"], UPLOADED_AT_ADMIN
        ),
        "user": _add_attachment(
            db_session, relation, seed_user["user_id"], UPLOADED_AT_USER
        ),
    }


@pytest.fixture
def jwt_token_foreign_user(test_app, db_session):
    user_id = uuid4()
    user = Users(
        user_id=user_id,
        login="foreign_user",
        name="Foreign User",
        role="user",
        created_by=user_id,
        deleted=False,
    )
    user.set_password("qweasdzcx")
    db_session.add(user)
    db_session.commit()
    with test_app.app_context():
        return create_session_bound_access_token(
            {"login": "foreign_user", "role": "user", "user_id": str(user_id)}
        )


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_list_returns_uploader_and_ms_timestamp_per_attachment(
    client, jwt_token_leader, two_uploads, seed_shift_report, seed_user, seed_admin
):
    response = client.get(
        f"/shift_reports/{seed_shift_report['shift_report_id']}/attachments",
        headers=_auth(jwt_token_leader),
    )

    assert response.status_code == 200
    items = {item["attachment_id"]: item for item in response.json["attachments"]}
    assert items[two_uploads["user"]]["created_by"] == {
        "id": seed_user["user_id"],
        "login": "test_user",
        "name": "Test User",
    }
    assert items[two_uploads["user"]]["created_at"] == UPLOADED_AT_USER
    assert items[two_uploads["admin"]]["created_by"] == {
        "id": seed_admin["user_id"],
        "login": "test_admin",
        "name": "Test Admin",
    }
    assert items[two_uploads["admin"]]["created_at"] == UPLOADED_AT_ADMIN
    # Newest first, unchanged ordering.
    assert [item["attachment_id"] for item in response.json["attachments"]] == [
        two_uploads["user"],
        two_uploads["admin"],
    ]


def test_shift_report_view_returns_nested_uploader(
    client, jwt_token_leader, two_uploads, seed_shift_report, seed_user
):
    response = client.get(
        f"/shift_reports/{seed_shift_report['shift_report_id']}/view",
        headers=_auth(jwt_token_leader),
    )

    assert response.status_code == 200
    attachments = response.json["shift_report"]["attachments"]
    assert attachments[0]["created_by"] == {
        "id": seed_user["user_id"],
        "login": "test_user",
        "name": "Test User",
    }
    assert attachments[0]["created_at"] == UPLOADED_AT_USER


def test_owner_can_list_and_download(
    client, jwt_token_user, two_uploads, seed_shift_report
):
    base = f"/shift_reports/{seed_shift_report['shift_report_id']}/attachments"

    listed = client.get(base, headers=_auth(jwt_token_user))
    downloaded = client.get(
        f"{base}/{two_uploads['admin']}/download", headers=_auth(jwt_token_user)
    )

    assert listed.status_code == 200
    assert len(listed.json["attachments"]) == 2
    assert downloaded.status_code == 200
    assert downloaded.data == b"%PDF-1.7"
    assert downloaded.mimetype == "application/pdf"


def test_foreign_user_cannot_list_or_download(
    client, jwt_token_foreign_user, two_uploads, seed_shift_report
):
    base = f"/shift_reports/{seed_shift_report['shift_report_id']}/attachments"

    listed = client.get(base, headers=_auth(jwt_token_foreign_user))
    downloaded = client.get(
        f"{base}/{two_uploads['admin']}/download",
        headers=_auth(jwt_token_foreign_user),
    )

    assert listed.status_code == 403
    assert "attachments" not in (listed.json or {}) or not listed.json["attachments"]
    assert downloaded.status_code == 403
    assert downloaded.data != b"%PDF-1.7"


def test_unauthenticated_request_is_rejected(client, two_uploads, seed_shift_report):
    response = client.get(
        f"/shift_reports/{seed_shift_report['shift_report_id']}/attachments"
    )

    assert response.status_code == 401


def test_list_loads_uploaders_in_a_single_query(two_uploads, seed_shift_report):
    statements: list[str] = []

    def count(conn, cursor, statement, *args):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db_globals.engine, "before_cursor_execute", count)
    try:
        attachments = SQLAlchemyAttachmentRepository().list_attachments(
            "shift_report", UUID(seed_shift_report["shift_report_id"])
        )
    finally:
        event.remove(db_globals.engine, "before_cursor_execute", count)

    assert {item.created_by_login for item in attachments} == {
        "test_user",
        "test_admin",
    }
    assert len(statements) == 1


def test_create_attachments_returns_uploader(seed_shift_report, seed_user):
    attachment = Attachment(
        attachment_id=uuid4(),
        name="new.pdf",
        s3_key=f"ok-service/test/{uuid4()}.pdf",
        file_size=8,
        checksum="checksum",
        meta={"content_type": "application/pdf"},
        created_at=UPLOADED_AT_USER,
        created_by=UUID(seed_user["user_id"]),
    )

    [created] = SQLAlchemyAttachmentRepository().create_attachments(
        "shift_report", UUID(seed_shift_report["shift_report_id"]), [attachment]
    )

    assert created.attachment_id == attachment.attachment_id
    assert created.created_at == UPLOADED_AT_USER
    assert (created.created_by_login, created.created_by_name) == (
        "test_user",
        "Test User",
    )


def test_unavailable_uploader_yields_null_login_and_name():
    uploader_id = uuid4()
    historical = Attachment(
        attachment_id=uuid4(),
        name="old.pdf",
        s3_key="ok-service/shift_reports/old.pdf",
        file_size=1,
        checksum="checksum",
        meta={},
        created_at=UPLOADED_AT_ADMIN,
        created_by=uploader_id,
    )

    class Repository:
        def list_attachments(self, target_type, target_id):
            return [historical]

    [item] = list_attachment_view_data("shift_report", uuid4(), Repository())

    assert item["created_by"] == {"id": str(uploader_id), "login": None, "name": None}
    assert item["created_at"] == UPLOADED_AT_ADMIN


def test_other_entities_keep_string_created_by(
    client, jwt_token_admin, db_session, seed_project, seed_admin
):
    def relation(attachment_id):
        return ProjectAttachments(
            project_id=UUID(seed_project["project_id"]), attachment_id=attachment_id
        )

    _add_attachment(db_session, relation, seed_admin["user_id"], UPLOADED_AT_ADMIN)

    response = client.get(
        f"/projects/{seed_project['project_id']}/attachments",
        headers=_auth(jwt_token_admin),
    )

    assert response.status_code == 200
    assert response.json["attachments"][0]["created_by"] == seed_admin["user_id"]


def test_swagger_documents_nested_uploader_only_for_shift_reports():
    app = Flask(__name__)
    api = Api(app)
    api.add_namespace(project_attachment_ns)
    api.add_namespace(shift_report_attachment_ns)

    definitions = app.test_client().get("/swagger.json").get_json()["definitions"]

    assert definitions["Attachment"]["properties"]["created_by"]["type"] == "string"
    shift_item = definitions["ShiftReportAttachmentView"]["properties"]
    assert shift_item["created_by"]["allOf"] == [
        {"$ref": "#/definitions/AttachmentUploader"}
    ]
    assert shift_item["created_at"]["type"] == "integer"
    assert set(definitions["AttachmentUploader"]["properties"]) == {
        "id",
        "login",
        "name",
    }
    list_path = "/shift_reports/{shift_report_id}/attachments"
    paths = app.test_client().get("/swagger.json").get_json()["paths"]
    assert paths[list_path]["get"]["responses"]["200"]["schema"]["$ref"] == (
        "#/definitions/ShiftReportAttachmentList"
    )
