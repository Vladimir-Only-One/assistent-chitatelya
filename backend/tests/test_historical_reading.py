from datetime import datetime, timedelta, timezone
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

from fastapi.testclient import TestClient
from app import jobs, reading
from app.dependencies import local_profile
from app.main import create_app
from app.reading_model import FixtureReading
from conftest import ORIGIN
from test_personalized_reading import setup_book, item, create, finish_reading

RETRO = '/api/portrait/retrospective'


def test_current_reading_keeps_legacy_request_hash(client, db):
    path, run = setup_book(client, db)
    essay, payload = create(client, path, run)
    legacy = {'goal': '', 'mode': 'neutral', 'pages': '1-2', 'context': [], 'run_id': payload['run_id']}
    expected = hashlib.sha256(json.dumps(legacy, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    with db.connect() as conn:
        row = conn.execute('SELECT request_hash FROM reading_essays WHERE id=%s', (essay['id'],)).fetchone()
    assert row['request_hash'] == expected
    assert client.post(path + '/readings', json=payload).json()['id'] == essay['id']


def moment(client):
    return client.get(RETRO + '/events').json()['events'][0]['at']


def preview(client, path, run, at):
    response = client.post(path + '/readings/preview', json={
        'run_id': run, 'goal': 'Выбор', 'context_mode': 'historical', 'history_at': at})
    assert response.status_code == 200, response.text
    return response.json()


def options(run, at, view, choice):
    return {'request_key': str(uuid4()), 'run_id': run, 'goal': 'Выбор', 'mode': 'moderate',
            'context_mode': 'historical', 'history_at': at, 'history_token': view['history_token'],
            'context': [{'id': choice['id'], 'version': choice['version']}]}


def test_historical_reading_is_separate_and_idempotent(client, db):
    path, run = setup_book(client, db)
    old = item(client, 'Выбор требует ответственности', sources=[{'kind': 'manual', 'text': 'Старая заметка'}])
    at = moment(client)
    assert client.patch('/api/portrait/' + old['id'], json={'version': 1, 'content': 'Выбор изменился'}).status_code == 200
    view = preview(client, path, run, at)
    assert view['history_complete'] and view['items'][0]['content'] == old['content']
    assert view['items'][0]['sources'][0]['text'] == 'Старая заметка'
    payload = options(run, at, view, view['items'][0])
    result = client.post(path + '/readings', json=payload)
    assert result.status_code == 202, result.text
    historical = result.json()
    assert client.post(path + '/readings', json=payload).json()['id'] == historical['id']
    finish_reading(db)
    url = path + '/readings/' + historical['id']
    saved = client.get(url).json()
    assert saved['status'] == 'ready' and saved['historical_at'] and saved['context'][0]['version'] == 1
    current, _ = create(client, path, run, mode='moderate', goal='Выбор', context=[{'id': old['id'], 'version': 2}])
    finish_reading(db)
    assert client.get(path + '/readings/' + current['id']).json()['context'][0]['content'] == 'Выбор изменился'
    assert client.get(url).json()['result'] == saved['result']
    assert 'Повторное чтение' in client.get(url + '/markdown').text
    assert client.delete('/api/portrait/' + old['id'] + '?version=2').status_code == 204
    assert client.get(url).status_code == 404


def test_historical_validation_rejection_and_deletion_between_preview_and_create(client, db):
    path, run = setup_book(client, db)
    rejected = item(client, 'Выбор гипотезы', origin='hypothesis', sources=[{'kind': 'manual', 'text': 'Основание'}])
    client.post('/api/portrait/' + rejected['id'] + '/review', json={'version': 1, 'confirmation': 'rejected'})
    at = moment(client)
    view = preview(client, path, run, at)
    assert view['items'] == []
    for bad in ('2000-01-01T00:00:00', (datetime.now(timezone.utc)+timedelta(days=1)).isoformat()):
        assert client.post(path + '/readings/preview', json={'run_id': run, 'context_mode': 'historical', 'history_at': bad}).status_code == 422
    a = item(client, 'Выбор решения')
    at = moment(client)
    view = preview(client, path, run, at)
    payload = options(run, at, view, next(i for i in view['items'] if i['id'] == a['id']))
    assert client.delete('/api/portrait/' + a['id'] + '?version=1').status_code == 204
    assert client.post(path + '/readings', json=payload).status_code == 409


def test_historical_incomplete_and_owner_isolation(client, db, stub):
    path, run = setup_book(client, db)
    a = item(client, 'Выбор первый')
    for version, content in ((1, 'Выбор второй'), (2, 'Выбор третий')):
        assert client.patch('/api/portrait/' + a['id'], json={'version': version, 'content': content}).status_code == 200
    at = moment(client)
    with db.connect() as conn:
        conn.execute('DELETE FROM portrait_history WHERE item_id=%s AND version=2', (a['id'],))
        other_id = conn.execute("INSERT INTO users(username) VALUES ('historical-other') RETURNING id").fetchone()['id']
    view = preview(client, path, run, at)
    assert not view['history_complete'] and view['items'][0]['version'] == 3
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {'id': other_id}
    with TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}) as other:
        assert other.post(path + '/readings/preview', json={
            'run_id': run, 'context_mode': 'historical', 'history_at': at}).status_code == 404
        assert other.post(path + '/readings', json=options(run, at, view, view['items'][0])).status_code == 404


def test_historical_shared_source_deletion_fences_worker(client, db, monkeypatch):
    path, run = setup_book(client, db)
    source = item(client, 'Отдельная карточка', sources=[{'kind': 'manual', 'text': 'Удаляемое основание'}])
    target = item(client, 'Выбор решения', sources=[{'kind': 'existing', 'source_id': source['sources'][0]['id']}])
    at = moment(client)
    assert client.patch('/api/portrait/' + target['id'], json={'version': 1, 'sources': []}).status_code == 200
    view = preview(client, path, run, at)
    payload = options(run, at, view, next(i for i in view['items'] if i['id'] == target['id']))
    response = client.post(path + '/readings', json=payload)
    assert response.status_code == 202, response.text
    essay = response.json()['id']
    entered, release = Event(), Event()
    original = FixtureReading.generate
    def slow(self, material, revision):
        entered.set()
        assert release.wait(10)
        return original(self, material, revision)
    monkeypatch.setattr(FixtureReading, 'generate', slow)
    claim = jobs.claim_job(db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(reading.process, db, claim)
        assert entered.wait(10)
        try:
            assert client.delete('/api/portrait/' + source['id'] + '?version=1').status_code == 204
        finally:
            release.set()
        task.result(timeout=10)
    assert client.get(path + '/readings/' + essay).status_code == 404
    assert client.get('/api/portrait/' + target['id']).status_code == 200


def test_optional_source_essay_is_not_modified(client, db):
    path, run = setup_book(client, db)
    a = item(client, 'Выбор решения')
    at = moment(client)
    original, _ = create(client, path, run)
    finish_reading(db)
    original_url = path + '/readings/' + original['id']
    before = client.get(original_url).json()
    view = preview(client, path, run, at)
    payload = options(run, at, view, view['items'][0]) | {'source_essay_id': original['id']}
    repeated = client.post(path + '/readings', json=payload)
    assert repeated.status_code == 202, repeated.text
    finish_reading(db)
    assert client.get(original_url).json() == before
    assert client.delete(original_url).status_code == 204
    assert client.get(path + '/readings/' + repeated.json()['id']).json()['source_essay_id'] is None
