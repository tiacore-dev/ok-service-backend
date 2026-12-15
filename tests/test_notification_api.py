from uuid import UUID, uuid4

import pytest

from app.adapters.notifications import SQLAlchemyNotificationRepository
from app.database.models import ApiKeys, KeyPermissionTypeRelations, PermissionTypes
from app.domain.api_keys import hash_api_key
from app.use_cases.notifications import CreateNotificationCommand, CreateNotificationUseCase
from app.utils.api_key_permissions import set_api_key_permissions


def headers(token, key=None):
    result = {"Authorization": f"Bearer {token}"}
    if key:
        result["API-Key"] = key
    return result


def create_notification(user_id):
    return CreateNotificationUseCase(SQLAlchemyNotificationRepository()).execute(
        CreateNotificationCommand(str(uuid4()), "test", "Title", "Text", (UUID(user_id),))
    )


def test_admin_bulk_contract_and_atomic_validation(client, db_session, seed_user, seed_admin, jwt_token_user, jwt_token_admin):
    payload = {"recipient_user_ids": [seed_user["user_id"], seed_admin["user_id"]],
               "title": "Title", "text": "Text", "link": "/work", "idempotency_key": "test-bulk"}
    admin = headers(jwt_token_admin)
    assert client.post('/notifications/admin/bulk', json=payload, headers=headers(jwt_token_user)).status_code == 403
    invalid = dict(payload, recipient_user_ids=[seed_user["user_id"], str(uuid4())], idempotency_key="invalid")
    assert client.post('/notifications/admin/bulk', json=invalid, headers=admin).status_code == 400
    first = client.post('/notifications/admin/bulk', json=payload, headers=admin)
    assert first.status_code == 201 and first.json['recipient_count'] == 2 and first.json['replayed'] is False
    again = client.post('/notifications/admin/bulk', json=payload, headers=admin)
    assert again.status_code == 200 and again.json['notification_id'] == first.json['notification_id'] and again.json['replayed'] is True
    assert client.post('/notifications/admin/bulk', json=dict(payload, text="changed"), headers=admin).status_code == 409
    history = client.get('/notifications', headers=headers(jwt_token_user))
    assert [item['notification_id'] for item in history.json['items']] == [first.json['notification_id']]
    assert client.get('/notifications/unread-count', headers=headers(jwt_token_user)).json == {'count': 1}
    client.set_cookie('browser_id', str(uuid4()))
    viewed = client.post(f"/notifications/{first.json['notification_id']}/view", headers=headers(jwt_token_user))
    assert viewed.status_code == 200
    assert client.get('/notifications/unread-count', headers=headers(jwt_token_user)).json == {'count': 0}
    assert client.get('/notifications/unread-count', headers=admin).json == {'count': 1}


def test_admin_bulk_api_key_never_replaces_admin_jwt(client, db_session, seed_user, jwt_token_user, jwt_token_admin):
    set_api_key_permissions()
    raw_key = 'bulk-key-test'
    key = ApiKeys(name='bulk test', api_key_hashed=hash_api_key(raw_key), expires_at=None)
    db_session.add(key)
    db_session.commit()
    payload = {'recipient_user_ids': [seed_user['user_id']], 'title': 't', 'text': 'b', 'idempotency_key': 'key'}
    assert client.post('/notifications/admin/bulk', json=payload, headers={'API-Key': raw_key}).status_code == 401
    assert client.post('/notifications/admin/bulk', json=payload, headers=headers(jwt_token_admin, raw_key)).status_code == 403
    permission = db_session.query(PermissionTypes).filter_by(code='notifications-admin-bulk').one()
    db_session.add(KeyPermissionTypeRelations(api_key_id=key.api_key_id, permission_type_id=permission.permission_type_id))
    db_session.commit()
    assert client.post('/notifications/admin/bulk', json=payload, headers=headers(jwt_token_user, raw_key)).status_code == 403
    assert client.post('/notifications/admin/bulk', json=payload, headers=headers(jwt_token_admin, raw_key)).status_code == 201


def test_history_count_view_and_ownership(client, db_session, seed_user, seed_admin, jwt_token_user, jwt_token_admin):
    db_session.rollback()
    own = create_notification(seed_user["user_id"])
    other = create_notification(seed_admin["user_id"])
    auth = headers(jwt_token_user)
    history = client.get('/notifications?limit=1&offset=0', headers=auth)
    assert history.status_code == 200
    assert [x['notification_id'] for x in history.json['items']] == [str(own.notification_id)]
    assert 'browser_id' not in history.json['items'][0]
    assert client.get('/notifications/unread-count', headers=auth).json == {'count': 1}
    admin_before = client.get(f'/notifications/admin/users/{seed_user["user_id"]}', headers=headers(jwt_token_admin))
    assert admin_before.status_code == 200 and admin_before.json['items'][0]['viewed'] is False
    assert client.get('/notifications/unread-count', headers=auth).json == {'count': 1}
    assert client.get('/notifications?limit=0', headers=auth).status_code == 400
    assert client.post(f'/notifications/{own.notification_id}/view', headers=auth).status_code == 401
    client.set_cookie('browser_id', 'invalid')
    assert client.post(f'/notifications/{own.notification_id}/view', headers=auth).status_code == 401
    client.set_cookie('browser_id', str(uuid4()))
    assert client.post(f'/notifications/{other.notification_id}/view', headers=auth).status_code == 404
    first = client.post(f'/notifications/{own.notification_id}/view', headers=auth)
    again = client.post(f'/notifications/{own.notification_id}/view', headers=auth)
    assert first.status_code == 200 and first.json['viewed_at'] == again.json['viewed_at']
    assert client.get('/notifications/unread-count', headers=auth).json == {'count': 0}
    assert client.get(f'/notifications/admin/users/{seed_user["user_id"]}', headers=auth).status_code == 403
    admin = client.get(f'/notifications/admin/users/{seed_user["user_id"]}', headers=headers(jwt_token_admin))
    assert admin.status_code == 200 and admin.json['items'][0]['viewed'] is True
    assert 'browser_id' not in admin.json['items'][0]
    assert client.get(f'/notifications/admin/users/{uuid4()}', headers=headers(jwt_token_admin)).status_code == 404
    assert client.get('/notifications').status_code == 401


def test_api_key_is_additional_permission_not_identity(client, db_session, seed_user, jwt_token_user, jwt_token_admin):
    set_api_key_permissions()
    raw_key = 'key-for-test'
    key = ApiKeys(name='notifications test', api_key_hashed=hash_api_key(raw_key), expires_at=None)
    db_session.add(key)
    db_session.commit()
    assert client.get('/notifications', headers={'API-Key': raw_key}).status_code == 401
    assert client.get('/notifications', headers=headers(jwt_token_user, '') | {'API-Key': ''}).status_code == 403
    assert client.get('/notifications', headers=headers(jwt_token_user, raw_key)).status_code == 403
    permission = db_session.query(PermissionTypes).filter_by(code='notifications-list').one()
    db_session.add(KeyPermissionTypeRelations(api_key_id=key.api_key_id, permission_type_id=permission.permission_type_id))
    admin_permission = db_session.query(PermissionTypes).filter_by(code='notifications-admin-list').one()
    db_session.add(KeyPermissionTypeRelations(api_key_id=key.api_key_id, permission_type_id=admin_permission.permission_type_id))
    db_session.commit()
    assert client.get('/notifications', headers=headers(jwt_token_user, raw_key)).status_code == 200
    assert client.get(f'/notifications/admin/users/{seed_user["user_id"]}', headers=headers(jwt_token_user, raw_key)).status_code == 403
    assert client.get(f'/notifications/admin/users/{seed_user["user_id"]}', headers=headers(jwt_token_admin, raw_key)).status_code == 200


def test_notification_routes_reject_revoked_session(client, seed_admin):
    login = client.post('/auth/login', json={'login': 'test_admin', 'password': 'qweasdzcx'})
    assert login.status_code == 200
    auth = headers(login.json['access_token'])
    assert client.post('/auth/logout', headers=auth).status_code == 204
    assert client.post('/notifications/admin/bulk', headers=auth, json={'recipient_user_ids': [seed_admin['user_id']], 'title': 't', 'text': 'b', 'idempotency_key': 'k'}).status_code == 401
    assert client.get('/notifications', headers=auth).status_code == 401
    assert client.get('/notifications/push/subscriptions', headers=auth).status_code == 401
    assert client.get(f'/notifications/admin/users/{seed_admin["user_id"]}', headers=auth).status_code == 401


def test_push_device_list_and_revoke(client, seed_admin, seed_user, jwt_token_user):
    login = client.post('/auth/login', json={'login': 'test_admin', 'password': 'qweasdzcx'})
    assert login.status_code == 200
    auth = headers(login.json['access_token'])
    registered = client.put('/notifications/push/subscription', headers=auth,
                            json={'platform': 'web', 'token': 'secret-fcm-token'})
    assert registered.status_code == 200
    listed = client.get('/notifications/push/subscriptions', headers=auth)
    assert listed.status_code == 200 and len(listed.json['items']) == 1
    assert 'secret-fcm-token' not in str(listed.json)
    subscription_id = registered.json['subscription_id']
    user_auth = headers(jwt_token_user)
    assert client.get('/notifications/push/subscriptions', headers=user_auth).json['items'] == []
    assert client.delete(f'/notifications/push/subscriptions/{subscription_id}', headers=user_auth).status_code == 404
    admin_list = client.get(f'/notifications/admin/users/{seed_admin["user_id"]}/push/subscriptions', headers=auth)
    assert admin_list.status_code == 200 and len(admin_list.json['items']) == 1
    assert 'secret-fcm-token' not in str(admin_list.json)
    assert client.delete(f'/notifications/push/subscriptions/{uuid4()}', headers=auth).status_code == 404
    assert client.delete(f'/notifications/push/subscriptions/{subscription_id}', headers=auth).status_code == 204
    assert client.delete(f'/notifications/push/subscriptions/{subscription_id}', headers=auth).status_code == 204
    assert client.get('/notifications/push/subscriptions', headers=auth).json['items'][0]['active'] is False


MAILING_FIELDS = {'mailing_id', 'notification_type', 'title', 'text', 'created_at', 'author_id',
                  'author_name', 'total_count', 'read_count', 'unread_count'}


def test_admin_mailing_journal_contract_and_access(client, db_session, seed_user, seed_admin, jwt_token_user, jwt_token_admin):
    admin, user = headers(jwt_token_admin), headers(jwt_token_user)
    assert client.get('/notifications/admin/mailings', headers=admin).json == {'items': [], 'offset': 0, 'limit': 50}
    payload = {'recipient_user_ids': [seed_user['user_id'], seed_admin['user_id']],
               'title': 'Payroll', 'text': 'Salary is paid', 'idempotency_key': 'journal'}
    sent = client.post('/notifications/admin/bulk', json=payload, headers=admin)
    assert sent.status_code == 201 and sent.json['mailing_id']
    mailing_id = sent.json['mailing_id']
    assert client.post('/notifications/admin/bulk', json=payload, headers=admin).json['mailing_id'] == mailing_id

    for path in ('', f'/{mailing_id}', f'/{mailing_id}/recipients'):
        assert client.get(f'/notifications/admin/mailings{path}', headers=user).status_code == 403
        assert client.get(f'/notifications/admin/mailings{path}').status_code == 401

    listed = client.get('/notifications/admin/mailings', headers=admin)
    assert listed.status_code == 200 and len(listed.json['items']) == 1
    item = listed.json['items'][0]
    assert set(item) == MAILING_FIELDS
    assert item['mailing_id'] == mailing_id and item['author_id'] == seed_admin['user_id']
    assert (item['total_count'], item['read_count'], item['unread_count']) == (2, 0, 2)

    client.set_cookie('browser_id', str(uuid4()))
    assert client.post(f"/notifications/{sent.json['notification_id']}/view", headers=user).status_code == 200
    detail = client.get(f'/notifications/admin/mailings/{mailing_id}', headers=admin)
    assert detail.status_code == 200 and set(detail.json) == MAILING_FIELDS
    assert (detail.json['total_count'], detail.json['read_count'], detail.json['unread_count']) == (2, 1, 1)
    filtered = client.get(f"/notifications/admin/mailings?recipient_id={seed_admin['user_id']}&search=SALARY", headers=admin)
    assert [(i['total_count'], i['read_count']) for i in filtered.json['items']] == [(2, 1)]

    recipients = client.get(f'/notifications/admin/mailings/{mailing_id}/recipients?limit=10', headers=admin)
    assert recipients.status_code == 200 and recipients.json['limit'] == 10
    by_user = {r['user_id']: r for r in recipients.json['items']}
    assert set(by_user) == {seed_user['user_id'], seed_admin['user_id']}
    assert set(by_user[seed_user['user_id']]) == {'notification_id', 'user_id', 'user_name', 'viewed', 'viewed_at'}
    assert by_user[seed_user['user_id']]['viewed'] is True and by_user[seed_admin['user_id']]['viewed'] is False
    # Inspecting the journal never marks the administrator's own copy read.
    assert client.get('/notifications/unread-count', headers=admin).json == {'count': 1}

    for query in ('recipient_id=nope', 'date_from=5&date_to=4', 'date_from=-1', 'limit=0',
                  'offset=-1', 'unknown=1', 'search=' + 'x' * 256):
        assert client.get(f'/notifications/admin/mailings?{query}', headers=admin).status_code == 400, query
    assert client.get(f'/notifications/admin/mailings/{mailing_id}/recipients?limit=101', headers=admin).status_code == 400
    assert client.get(f'/notifications/admin/mailings/{uuid4()}', headers=admin).status_code == 404
    assert client.get(f'/notifications/admin/mailings/{uuid4()}/recipients', headers=admin).status_code == 404
    assert client.get('/notifications/admin/mailings/not-a-uuid', headers=admin).status_code == 404


def test_admin_mailing_journal_api_key_needs_exact_permission(client, db_session, seed_user, jwt_token_user, jwt_token_admin):
    set_api_key_permissions()
    raw_key = 'mailings-key-test'
    key = ApiKeys(name='mailings test', api_key_hashed=hash_api_key(raw_key), expires_at=None)
    db_session.add(key)
    db_session.commit()
    path = '/notifications/admin/mailings'
    assert client.get(path, headers={'API-Key': raw_key}).status_code == 401
    assert client.get(path, headers=headers(jwt_token_admin, raw_key)).status_code == 403
    permission = db_session.query(PermissionTypes).filter_by(code='notifications-admin-mailings-list').one()
    db_session.add(KeyPermissionTypeRelations(api_key_id=key.api_key_id, permission_type_id=permission.permission_type_id))
    db_session.commit()
    assert client.get(path, headers=headers(jwt_token_user, raw_key)).status_code == 403
    assert client.get(path, headers=headers(jwt_token_admin, raw_key)).status_code == 200
    # The list permission does not cover detail or recipients.
    assert client.get(f'{path}/{uuid4()}', headers=headers(jwt_token_admin, raw_key)).status_code == 403
    assert client.get(f'{path}/{uuid4()}/recipients', headers=headers(jwt_token_admin, raw_key)).status_code == 403


def test_mailing_journal_swagger():
    from flask import Flask
    from flask_restx import Api

    from app.web.notifications.routes import notification_ns

    app = Flask(__name__)
    api = Api(app)
    api.add_namespace(notification_ns)
    spec = app.test_client().get('/swagger.json').get_json()
    listing = spec['paths']['/notifications/admin/mailings']['get']
    assert {p['name'] for p in listing['parameters']} == {'offset', 'limit', 'search', 'recipient_id', 'date_from', 'date_to'}
    assert listing['responses']['200']['schema']['$ref'].endswith('NotificationMailingList')
    assert spec['paths']['/notifications/admin/mailings/{mailing_id}']['get']['responses']['200']['schema']['$ref'].endswith('NotificationMailing')
    recipients = spec['paths']['/notifications/admin/mailings/{mailing_id}/recipients']['get']
    assert recipients['responses']['200']['schema']['$ref'].endswith('NotificationMailingRecipientList')
    assert set(spec['definitions']['NotificationMailing']['properties']) == MAILING_FIELDS
    assert 'browser_id' not in spec['definitions']['NotificationMailingRecipient']['properties']


@pytest.mark.parametrize('token, user_key', [
    ('jwt_token_manager', 'seed_manager'),
    ('jwt_token_leader', 'seed_leader'),
    ('jwt_token_user', 'seed_user'),
])
def test_admin_mailings_are_admin_only_personal_inbox_stays_open(client, request, db_session, seed_admin, token, user_key):
    """OK-157: every administrative mailing route is 403 for non-admins; nothing is written."""
    from app.database.models import NotificationMailings, Notifications

    me = request.getfixturevalue(user_key)
    auth = headers(request.getfixturevalue(token))
    mailing_id, target = uuid4(), seed_admin['user_id']
    bulk = {'recipient_user_ids': [me['user_id']], 'title': 'T', 'text': 'X', 'idempotency_key': 'ok-157'}
    assert client.post('/notifications/admin/bulk', json=bulk, headers=auth).status_code == 403
    for path in ('/admin/mailings', f'/admin/mailings?search=T&recipient_id={target}&date_from=0&date_to=1',
                 f'/admin/mailings/{mailing_id}', f'/admin/mailings/{mailing_id}/recipients',
                 f'/admin/users/{target}', f'/admin/users/{target}/push/subscriptions'):
        assert client.get(f'/notifications{path}', headers=auth).status_code == 403, path
    assert db_session.query(NotificationMailings).count() == 0
    assert db_session.query(Notifications).count() == 0

    # Personal notifications keep working for the same role.
    notification = create_notification(me['user_id'])
    assert client.get('/notifications/unread-count', headers=auth).json == {'count': 1}
    assert len(client.get('/notifications', headers=auth).json['items']) == 1
    client.set_cookie('browser_id', str(uuid4()))
    assert client.post(f'/notifications/{notification.notification_id}/view', headers=auth).status_code == 200
    assert client.get('/notifications/unread-count', headers=auth).json == {'count': 0}
