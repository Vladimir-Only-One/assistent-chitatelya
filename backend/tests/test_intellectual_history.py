from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.dependencies import local_profile
from app.main import create_app
from conftest import ORIGIN
from test_library import process_next, upload
from test_personalized_reading import create, finish_reading, item, setup_book
from test_work_analysis import finish


def ready_essay(client, db, path, run, **options):
    row, _ = create(client, path, run, **options)
    finish_reading(db)
    assert client.get(path + '/readings/' + row['id']).json()['status'] == 'ready'
    return row['id']


def compare(client, path, left, right):
    return client.get(path + '/reading-comparison', params={'left': left, 'right': right})


def test_comparison_coordinates_versions_and_deletion(client, db):
    path, run = setup_book(client, db)
    portrait = item(client, 'Выбор требует ответственности')
    first = ready_essay(client, db, path, run)
    assert client.patch('/api/portrait/' + portrait['id'], json={'version': 1, 'content': 'Выбор изменился'}).status_code == 200
    second = ready_essay(client, db, path, run, mode='moderate', goal='Выбор',
                         context=[{'id': portrait['id'], 'version': 2}])
    response = compare(client, path, first, second)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['compatible'] and result['overlaps']
    assert any(s['shared'] for s in result['source_comparison'])
    assert result['context_comparison'][0]['left'] is None
    assert result['context_comparison'][0]['right']['version'] == 2
    assert 'personal' in result['note_kinds']['right_only']
    assert compare(client, path, first, first).status_code == 422
    assert client.delete('/api/portrait/' + portrait['id'] + '?version=2').status_code == 204
    assert compare(client, path, first, second).status_code == 404
    assert client.get('/api/intellectual-history/reading/' + second).status_code == 404
    assert client.get(path + '/readings/' + first + '/markdown').status_code == 200


def test_comparison_scope_readiness_and_incompatible_sources(client, db, stub):
    path, run = setup_book(client, db)
    first = ready_essay(client, db, path, run)
    other_run = client.post(path + '/work', json={'chunk_size': 1400}).json()['id']
    finish(db)
    second = ready_essay(client, db, path, other_run)
    with db.connect() as conn:
        conn.execute("UPDATE work_runs SET text_hash='different-original' WHERE id=%s", (other_run,))
        owner = conn.execute('SELECT owner_id FROM reading_essays WHERE id=%s', (first,)).fetchone()['owner_id']
        other = conn.execute("INSERT INTO users(username) VALUES ('history-other') RETURNING id").fetchone()['id']
    result = compare(client, path, first, second).json()
    assert not result['compatible'] and result['different_runs'] and not result['overlaps']
    assert not any(s['shared'] for s in result['source_comparison'])
    uploaded = upload(client, 'other.txt', 'Другой вымышленный текст о выборе.'.encode()).json()
    process_next(db)
    other_book = '/api/books/' + uploaded['book']['id']
    assert compare(client, other_book, first, second).status_code == 404
    pending, _ = create(client, path, run)
    assert compare(client, path, first, pending['id']).status_code == 409
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {'id': other}
    with TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}) as foreign:
        assert compare(foreign, path, first, second).status_code == 404
        assert foreign.get('/api/intellectual-history').json()['events'] == []
        assert foreign.get('/api/intellectual-history/reading/' + first).status_code == 404


def test_timeline_filters_sources_and_deletions(client, db, stub):
    private = client.post('/api/interviews', json={'mode': 'private', 'acknowledged': True}).json()['session']['id']
    secret = 'Вымышленная приватная реплика вне истории'
    assert client.post(f'/api/interviews/{private}/messages', params={'private_session': True},
                       json={'request_key': str(uuid4()), 'content': secret}).status_code == 200
    path, run = setup_book(client, db)
    portrait = item(client, 'Первая позиция', valid_from='2020-01-01')
    essay = ready_essay(client, db, path, run)
    selection = {'essay_id': essay, 'paragraph': 0, 'note_index': None, 'request_key': str(uuid4())}
    question = client.post('/api/discussion/reflections', json={**selection, 'kind': 'question', 'content': 'Почему?'}).json()
    assert client.patch('/api/discussion/reflections/' + question['id'], json={
        'version': 1, 'content': 'Почему герой молчит?', 'status': 'closed'}).status_code == 200
    base = '/api/intellectual-history'
    all_events = client.get(base).json()
    assert private not in str(all_events) and secret not in str(all_events)
    assert {e['kind'] for e in all_events['events']} == {'portrait', 'reading', 'question'}
    filtered = client.get(base, params={'kind': 'question', 'limit': 1}).json()
    assert filtered['total'] == 1 and filtered['events'][0]['status'] == 'closed'
    assert client.get(base, params={'offset': 1, 'limit': 1}).json()['events'][0]['id'] != all_events['events'][0]['id']
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert client.get(base, params={'start': future}).json()['total'] == 0
    assert client.get(base, params={'start': future, 'end': '2000-01-01T00:00:00Z'}).status_code == 422
    assert client.get(base, params={'start': '2020-01-01T00:00:00'}).status_code == 422
    detail = client.get(base + '/portrait/' + portrait['id'], params={'version': 1}).json()
    assert detail['value']['current']['valid_from'] == '2020-01-01'
    assert client.get(base + '/question/' + question['id']).json()['value']['status'] == 'closed'
    assert client.get(base + '/reflection/' + question['id']).status_code == 404
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES ('timeline-other') RETURNING id").fetchone()['id']
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {'id': other}
    with TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}) as foreign:
        for kind, identity in [('portrait', portrait['id']), ('question', question['id']), ('reading', essay)]:
            assert foreign.get(f'{base}/{kind}/{identity}').status_code == 404
    assert client.delete('/api/portrait/' + portrait['id'] + '?version=1').status_code == 204
    assert client.get(base + '/portrait/' + portrait['id']).status_code == 404
    assert client.delete(path + '/readings/' + essay).status_code == 204
    assert client.get(base).json()['total'] == 0
    assert client.get(base + '/question/' + question['id']).status_code == 404


def test_comparison_retains_versions_and_rejects_unverified_coordinates(client, db):
    path, run = setup_book(client, db)
    portrait = item(client, 'Выбор первой версии')
    first = ready_essay(client, db, path, run, mode='moderate', goal='Выбор',
                        context=[{'id': portrait['id'], 'version': 1}])
    assert client.patch('/api/portrait/' + portrait['id'], json={'version': 1, 'content': 'Выбор второй версии'}).status_code == 200
    second = ready_essay(client, db, path, run, mode='moderate', goal='Выбор',
                         context=[{'id': portrait['id'], 'version': 2}])
    result = compare(client, path, first, second).json()
    context = result['context_comparison'][0]
    assert context['left']['version'] == 1 and context['right']['version'] == 2
    assert context['left']['content'] != context['right']['content']
    with db.connect() as conn:
        conn.execute("UPDATE work_chunks SET content='Повреждённый фрагмент' WHERE run_id=%s", (run,))
    result = compare(client, path, first, second).json()
    assert not result['overlaps'] and result['left']['paragraphs'][0]['unavailable']


def test_saved_free_conversation_reflections_and_private_exclusion(client, db, stub):
    free = client.post('/api/interviews', json={'mode': 'free', 'acknowledged': True}).json()['session']['id']
    saved = client.post(f'/api/interviews/{free}/reflections', json={
        'request_key': str(uuid4()), 'kind': 'reflection', 'content': 'Сохранённое размышление'})
    assert saved.status_code == 200
    identity = saved.json()['reflections'][0]['id']
    base = '/api/intellectual-history'
    events = client.get(base, params={'kind': 'conversation_reflection'}).json()
    assert events['total'] == 1 and events['events'][0]['session_id'] == free
    detail = client.get(base + '/conversation_reflection/' + identity).json()['value']
    assert detail['content'] == 'Сохранённое размышление' and detail['session_id'] == free
    private = client.post('/api/interviews', json={'mode': 'private', 'acknowledged': True}).json()['session']['id']
    assert private not in str(client.get(base).json())
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES ('free-history-other') RETURNING id").fetchone()['id']
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {'id': other}
    with TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}) as foreign:
        assert foreign.get(base, params={'kind': 'conversation_reflection'}).json()['total'] == 0
        assert foreign.get(base + '/conversation_reflection/' + identity).status_code == 404
    assert client.delete('/api/interviews/' + free).status_code == 204
    assert client.get(base + '/conversation_reflection/' + identity).status_code == 404
