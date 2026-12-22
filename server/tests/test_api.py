import base64
import json
from pathlib import Path

import pytest

BACKUP = {
    'app': 'maktaba-smart',
    'version': '1.0.0',
    'settings': {'libraryName': 'Bibliothèque test', 'invPrefix': 'INV-', 'invPad': 5, 'loanDays': 14},
    'books': [{
        'id': 'b1',
        'title': 'Les Misérables',
        'isbn': '978-2-07-040918-9',
        'authors': [{'name': 'Victor Hugo', 'role': 'author'}],
        'subjects': ['Roman'],
        'ddc': '843.7',
        'addedAt': 1700000000000,
        'updatedAt': 1700000001000,
        'copies': [
            {'id': 'c1', 'copyNo': 1, 'invNo': 'INV-00001', 'availability': 'available',
             'location': {'room': 'Salle A', 'shelf': 'H-01', 'level': '1'}},
            {'id': 'c2', 'copyNo': 2, 'invNo': 'INV-00002', 'availability': 'loaned',
             'loan': {'loanId': 'l1', 'borrower': 'Claire Martin', 'due': '2026-01-05'}},
        ],
    }],
    'members': [{'id': 'm1', 'memberNo': 'M-00001', 'name': 'Claire Martin', 'cardCode': 'M-00001', 'maxLoans': 3}],
    'loans': [{'id': 'l1', 'bookId': 'b1', 'copyId': 'c2', 'memberId': 'm1', 'borrower': 'Claire Martin',
               'invNo': 'INV-00002', 'bookTitle': 'Les Misérables', 'loanedAt': '2025-12-22',
               'dueAt': '2026-01-05', 'returnedAt': None}],
    'reservations': [],
    'covers': [{'id': 'b1', 'data': 'data:image/jpeg;base64,' + base64.b64encode(b'fake-jpeg').decode()}],
}


def login(client, username='admin', password='adminpass123'):
    return client.post('/api/v1/auth/login', json={'username': username, 'password': password})


def import_backup(client):
    payload = json.dumps(BACKUP).encode('utf-8')
    return client.post(
        '/api/v1/migration/import-pwa',
        files={'file': ('backup.json', payload, 'application/json')},
    )


def test_health(client):
    r = client.get('/api/v1/health')
    assert r.status_code == 200
    assert r.json()['status'] == 'ok'


def test_pwa_served(client):
    root = Path(__file__).resolve().parents[2]
    if not (root / 'index.html').exists():
        pytest.skip('PWA files not present')
    r = client.get('/app/')
    assert r.status_code == 200
    assert 'text/html' in r.headers['content-type']
    assert client.get('/app/sw.js').status_code == 200
    assert client.get('/app/manifest.json').status_code == 200
    assert client.get('/app/.env').status_code == 404
    assert client.get('/app/does-not-exist.js').status_code == 404


def test_login_required(client):
    assert client.get('/api/v1/auth/me').status_code == 401


def test_login_wrong_password(client):
    assert login(client, password='nope').status_code == 401


def test_login_and_me(client):
    r = login(client)
    assert r.status_code == 200
    assert r.json()['role'] == 'admin'
    me = client.get('/api/v1/auth/me')
    assert me.status_code == 200
    assert me.json()['username'] == 'admin'
    assert 'password' not in json.dumps(me.json())


def test_role_guard(client):
    assert login(client).status_code == 200
    r = client.post('/api/v1/users', json={'username': 'reader1', 'password': 'readerpass', 'role': 'reader'})
    assert r.status_code == 201
    assert login(client, 'reader1', 'readerpass').status_code == 200
    assert client.get('/api/v1/users').status_code == 403


def test_last_admin_guard(client):
    login(client)
    users = client.get('/api/v1/users').json()
    admin = next(u for u in users if u['role'] == 'admin')
    r = client.patch(f"/api/v1/users/{admin['id']}", json={'role': 'librarian'})
    assert r.status_code == 400
    assert r.json()['detail'] == 'last_admin'


def test_migration_requires_auth(client):
    payload = json.dumps(BACKUP).encode('utf-8')
    r = client.post('/api/v1/migration/import-pwa', files={'file': ('b.json', payload, 'application/json')})
    assert r.status_code == 401


def test_migration_invalid_backup(client):
    login(client)
    r = client.post('/api/v1/migration/import-pwa', files={'file': ('b.json', b'{"foo": 1}', 'application/json')})
    assert r.status_code == 400


def test_migration_import_idempotent(client, tmp_root):
    login(client)
    r = import_backup(client)
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep['books_created'] == 1
    assert rep['copies'] == 2
    assert rep['members'] == 1
    assert rep['loans'] == 1
    assert rep['covers'] == 1
    assert rep['errors'] == []
    assert 'libraryName' in rep['settings']

    r2 = import_backup(client)
    rep2 = r2.json()
    assert rep2['books_created'] == 0
    assert rep2['books_updated'] == 1
    assert rep2['copies'] == 2

    from app.config import get_settings
    from app.db import SessionLocal
    from app.models import Book, BookAuthor, Copy, Loan, Member

    db = SessionLocal()
    try:
        assert db.query(Book).count() == 1
        assert db.query(Copy).count() == 2
        assert db.query(Loan).count() == 1
        assert db.query(Member).count() == 1
        assert db.query(BookAuthor).count() == 1
    finally:
        db.close()
    cover = Path(get_settings().cover_dir) / 'b1.jpg'
    assert cover.exists()


SYNC_BOOK = {
    'id': 'sb1',
    'title': 'Sync Book',
    'authors': [{'name': 'Auteur', 'role': 'author'}],
    'copies': [{'id': 'sc1', 'copyNo': 1, 'invNo': 'INV-S1', 'availability': 'available',
                'location': {'room': 'R', 'shelf': 'S', 'level': '1'}}],
    'addedAt': 1700000000000,
    'updatedAt': 1700000000001,
}


def sync_push(client, changes, device='dev-test'):
    return client.post('/api/v1/sync/push', json={'device_id': device, 'changes': changes})


def test_token_auth(client):
    r = client.post('/api/v1/auth/token', json={'username': 'admin', 'password': 'adminpass123'})
    assert r.status_code == 200
    token = r.json()['token']
    assert client.get('/api/v1/auth/me').status_code == 401
    me = client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + token})
    assert me.status_code == 200
    assert me.json()['username'] == 'admin'


def test_sync_requires_auth(client):
    assert client.post('/api/v1/sync/push', json={'changes': []}).status_code == 401


def test_sync_push_pull_conflict_delete(client):
    login(client)

    r = sync_push(client, [{'table': 'books', 'id': 'sb1', 'op': 'upsert', 'base_rev': 0, 'change_id': 'c1', 'data': SYNC_BOOK}])
    res = r.json()['results'][0]
    assert res['status'] == 'applied' and res['rev'] == 1, res

    # même change_id rejoué (réessai réseau) -> appliqué sans nouvelle révision
    r = sync_push(client, [{'table': 'books', 'id': 'sb1', 'op': 'upsert', 'base_rev': 0, 'change_id': 'c1', 'data': SYNC_BOOK}])
    res = r.json()['results'][0]
    assert res['status'] == 'applied' and res['rev'] == 1

    v2 = dict(SYNC_BOOK, title='Sync Book v2', updatedAt=1700000000002)
    r = sync_push(client, [{'table': 'books', 'id': 'sb1', 'op': 'upsert', 'base_rev': 1, 'change_id': 'c2', 'data': v2}])
    assert r.json()['results'][0]['rev'] == 2

    # base_rev périmée -> conflit avec la version serveur
    r = sync_push(client, [{'table': 'books', 'id': 'sb1', 'op': 'upsert', 'base_rev': 1, 'change_id': 'c3', 'data': dict(SYNC_BOOK, title='stale')}])
    res = r.json()['results'][0]
    assert res['status'] == 'conflict'
    assert res['rev'] == 2
    assert res['server']['title'] == 'Sync Book v2'

    # adhérent
    r = sync_push(client, [{'table': 'members', 'id': 'sm1', 'base_rev': 0, 'change_id': 'm1',
                            'data': {'id': 'sm1', 'memberNo': 'M-S1', 'name': 'Sync Member'}}])
    assert r.json()['results'][0]['status'] == 'applied'

    # pull : les changements des autres appareils sont renvoyés
    all_changes = client.get('/api/v1/sync/pull?since=0&limit=500').json()['changes']
    own = [c for c in all_changes if c['table'] == 'books' and c['id'] == 'sb1']
    assert len(own) == 2
    # pull en excluant son propre appareil
    filtered = client.get('/api/v1/sync/pull?since=0&limit=500&device_id=dev-test').json()['changes']
    assert not [c for c in filtered if c['table'] == 'books' and c['id'] == 'sb1']

    # suppression (tombstone)
    r = sync_push(client, [{'table': 'books', 'id': 'sb1', 'op': 'delete', 'base_rev': 2, 'change_id': 'c4'}])
    res = r.json()['results'][0]
    assert res['status'] == 'applied' and res['rev'] == 3
    after = client.get('/api/v1/sync/pull?since=0&limit=500').json()['changes']
    assert any(c['table'] == 'books' and c['id'] == 'sb1' and c['op'] == 'delete' for c in after)

    # un upsert après suppression repart de la révision du tombstone
    r = sync_push(client, [{'table': 'books', 'id': 'sb1', 'base_rev': 0, 'change_id': 'c5', 'data': SYNC_BOOK}])
    assert r.json()['results'][0]['rev'] == 4


def test_sync_cover(client):
    login(client)
    data = 'data:image/png;base64,' + base64.b64encode(b'pngdata').decode()
    r = sync_push(client, [{'table': 'covers', 'id': 'sb1', 'op': 'upsert', 'change_id': 'cv1', 'data': {'id': 'sb1', 'data': data}}])
    assert r.json()['results'][0]['status'] == 'applied'
    from app.config import get_settings
    assert (Path(get_settings().cover_dir) / 'sb1.png').exists()


def test_portal_page_served(client):
    r = client.get('/portal/')
    assert r.status_code == 200
    assert 'text/html' in r.headers['content-type']


def test_portal_search_public(client):
    r = client.get('/api/v1/portal/search?q=Victor')
    assert r.status_code == 200
    data = r.json()
    assert data['total'] >= 1
    item = data['items'][0]
    dumped = json.dumps(item)
    assert 'borrower' not in dumped and 'contact' not in dumped
    assert 'available' in item and 'copies' in item


def test_portal_requires_login_for_reservation(client):
    assert client.post('/api/v1/portal/reservations', json={'book_id': 'b1'}).status_code == 401


def test_portal_reader_reserve_cancel(client):
    login(client)
    r = client.post('/api/v1/users', json={'username': 'lucie', 'password': 'luciepass', 'role': 'reader', 'member_id': 'm1'})
    assert r.status_code == 201, r.text
    client.post('/api/v1/auth/logout')
    assert login(client, 'lucie', 'luciepass').status_code == 200

    me = client.get('/api/v1/portal/me').json()
    assert me['member']['name'] == 'Claire Martin'

    r = client.post('/api/v1/portal/reservations', json={'book_id': 'b1'})
    assert r.status_code == 201, r.text
    res = r.json()
    assert res['status'] in ('pending', 'ready')
    assert res['queuePos'] == 1

    assert client.post('/api/v1/portal/reservations', json={'book_id': 'b1'}).status_code == 409
    assert client.get('/api/v1/users').status_code == 403

    me = client.get('/api/v1/portal/me').json()
    assert any(x['id'] == res['id'] for x in me['reservations'])

    from app.db import SessionLocal
    from app.models import SyncChange

    db = SessionLocal()
    try:
        assert db.query(SyncChange).filter(SyncChange.table_name == 'reservations').count() >= 1
    finally:
        db.close()

    assert client.delete(f"/api/v1/portal/reservations/{res['id']}").status_code == 200
    me = client.get('/api/v1/portal/me').json()
    assert not any(x['id'] == res['id'] for x in me['reservations'])


def test_member_account_lookup(client):
    login(client)
    r = client.post('/api/v1/users', json={'username': 'acct_check', 'password': 'secret123', 'role': 'reader', 'member_id': 'm1'})
    assert r.status_code in (201, 409)
    account = client.get('/api/v1/users/by-member/m1').json()
    assert account and account['member_id'] == 'm1'
    assert client.get('/api/v1/users/by-member/unknown-member').json() is None
    client.post('/api/v1/auth/logout')
    assert login(client, 'acct_check', 'secret123').status_code == 200
    assert client.get('/api/v1/users/by-member/m1').status_code == 403


def _unimarc_sample() -> bytes:
    from app.unimarc import build_iso2709

    rec = {'fields': [
        {'tag': '001', 'data': 'imp-1'},
        {'tag': '010', 'ind1': ' ', 'ind2': ' ', 'subfields': [('a', '9781234567890')]},
        {'tag': '101', 'ind1': ' ', 'ind2': ' ', 'subfields': [('a', 'fre')]},
        {'tag': '200', 'ind1': '1', 'ind2': ' ', 'subfields': [('a', 'Notice importée'), ('e', 'sous-titre'), ('f', 'Émile Zola')]},
        {'tag': '210', 'ind1': ' ', 'ind2': ' ', 'subfields': [('c', 'Éditeur'), ('d', '1998')]},
        {'tag': '676', 'ind1': ' ', 'ind2': ' ', 'subfields': [('a', '843.8')]},
        {'tag': '995', 'ind1': ' ', 'ind2': ' ', 'subfields': [('j', 'UNI-001'), ('k', '843 ZOL 1')]},
        {'tag': '995', 'ind1': ' ', 'ind2': ' ', 'subfields': [('j', 'UNI-002'), ('a', 'Salle B')]},
    ]}
    return build_iso2709([rec])


def test_unimarc_structure():
    from app.unimarc import parse_iso2709

    data = _unimarc_sample()
    assert data[-1:] == b'\x1d'
    leader = data[:24].decode('ascii')
    assert int(leader[0:5]) == len(data)
    base = int(leader[12:17])
    assert base > 24
    records = parse_iso2709(data)
    assert len(records) == 1
    tags = [f['tag'] for f in records[0]['fields']]
    assert '200' in tags and tags.count('995') == 2


def test_unimarc_requires_auth(client):
    assert client.get('/api/v1/unimarc/export').status_code == 401


def test_unimarc_import_dry_run_and_real(client):
    login(client)
    data = _unimarc_sample()

    r = client.post('/api/v1/unimarc/import?dry_run=true', files={'file': ('sample.mrc', data, 'application/marc')})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep['created'] == 1 and rep['copies'] == 2 and rep['dry_run'] is True

    from app.db import SessionLocal
    from app.models import Book

    db = SessionLocal()
    try:
        assert db.query(Book).filter(Book.id == 'imp-1').count() == 0
    finally:
        db.close()

    r = client.post('/api/v1/unimarc/import?dry_run=false', files={'file': ('sample.mrc', data, 'application/marc')})
    rep = r.json()
    assert rep['created'] == 1 and rep['copies'] == 2

    from app.models import Copy

    db = SessionLocal()
    try:
        invs = sorted(c.inv_no for c in db.query(Copy).filter(Copy.book_id == 'imp-1').all())
        assert invs == ['UNI-001', 'UNI-002']
    finally:
        db.close()

    r = client.post('/api/v1/unimarc/import?dry_run=false', files={'file': ('sample.mrc', data, 'application/marc')})
    rep = r.json()
    assert rep['created'] == 0 and rep['merged'] == 1 and rep['copies'] == 0


def test_unimarc_export(client):
    login(client)
    r = client.get('/api/v1/unimarc/export')
    assert r.status_code == 200
    assert 'attachment' in r.headers['content-disposition']

    from app.unimarc import parse_iso2709

    records = parse_iso2709(r.content)
    assert len(records) >= 2
    target = next(
        rec for rec in records
        if any(f['tag'] == '001' and f.get('data') == 'imp-1' for f in rec['fields'])
    )
    items = [dict(f['subfields']) for f in target['fields'] if f['tag'] == '995']
    assert len(items) == 2
    assert sorted(i.get('j') for i in items) == ['UNI-001', 'UNI-002']

    b1 = next(
        rec for rec in records
        if any(f['tag'] == '001' and f.get('data') == 'b1' for f in rec['fields'])
    )
    assert any(f['tag'] == '200' and dict(f['subfields']).get('a') == 'Les Misérables' for f in b1['fields'])
    assert any(f['tag'] == '010' for f in b1['fields'])

