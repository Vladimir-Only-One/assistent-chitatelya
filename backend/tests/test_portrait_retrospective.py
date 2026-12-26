from datetime import datetime, timedelta, timezone
import json

from fastapi.testclient import TestClient

from app.dependencies import local_profile
from app.main import create_app
from conftest import ORIGIN
from test_portrait import connect_items, edit, erase, get, history, item, review
from test_interviews import local, model, start, send, propose, review as review_candidate

BASE = '/api/portrait/retrospective'


def events(client):
    response = client.get(BASE + '/events')
    assert response.status_code == 200
    return response.json()


def state(client, at):
    response = client.get(BASE + '/state', params={'at': at})
    assert response.status_code == 200, response.text
    return response.json()


def value(snapshot, item_id):
    return next(row['value'] for row in snapshot['items'] if row['id'] == item_id)


def test_empty_and_validated_dates(client):
    assert events(client) == {'events': [], 'total': 0, 'complete': True}
    assert state(client, '2000-01-01T00:00:00Z')['items'] == []
    assert client.get(BASE + '/state', params={'at': '2020-01-01T00:00:00'}).status_code == 422
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert client.get(BASE + '/state', params={'at': future}).status_code == 422
    assert client.get(BASE + '/events', params={'limit': 101}).status_code == 422
    assert client.get(BASE + '/events', params={'action': 'unknown'}).status_code == 422


def test_versions_review_links_and_read_only(client):
    a = item(client, content='Первая позиция', origin='hypothesis',
             sources=[{'kind': 'manual', 'text': 'Основание', 'occurred_on': '2020-01-01'}],
             valid_from='2019-01-01')
    first = events(client)['events'][0]['at']
    a = review(client, a, 'confirmed').json()
    a = edit(client, a, content='Уточнённая позиция', reason='Новое условие').json()
    b = item(client, content='Второй вопрос')
    a = connect_items(client, a, b).json()
    linked = events(client)['events'][0]
    assert linked['action'] == 'link_added' and len(linked['items']) == 2
    before_link = (datetime.fromisoformat(linked['at']) - timedelta(microseconds=1)).isoformat()
    assert value(state(client, first), a['id'])['content'] == 'Первая позиция'
    assert value(state(client, first), a['id'])['confirmation'] == 'unconfirmed'
    assert not value(state(client, before_link), a['id'])['links']
    snapshot = state(client, linked['at'])
    assert len(value(snapshot, a['id'])['links']) == len(value(snapshot, b['id'])['links']) == 1
    assert value(snapshot, a['id'])['valid_from'] == '2019-01-01'
    versions = client.get(BASE + '/items/' + a['id']).json()
    assert versions[0]['action'] == 'link_added'
    assert any(v['reason'] == 'Новое условие' and v['previous']['content'] == 'Первая позиция' for v in versions)
    link = a['links'][0]
    assert client.delete(f"/api/portrait/{a['id']}/links/{link['id']}?version={a['version']}").status_code == 200
    removed = events(client)['events'][0]
    assert removed['action'] == 'link_removed'
    assert not value(state(client, removed['at']), a['id'])['links']
    assert value(state(client, linked['at']), a['id'])['links']
    assert client.get(BASE + '/events', params={'action': 'reviewed', 'limit': 1}).json()['total'] == 1
    assert get(client, a)['version'] == a['version'] + 1


def test_deletion_removes_item_and_links_from_all_cuts_and_owner_isolation(client, db, stub):
    a = item(client, content='Удаляемое уникальное содержание', sources=[{'kind': 'manual', 'text': 'Удаляемое основание'}])
    b = item(client, content='Сохраняемая запись')
    a = connect_items(client, a, b).json()
    at = events(client)['events'][0]['at']
    with db.connect() as conn:
        other = conn.execute("INSERT INTO users(username) VALUES ('retro-other') RETURNING id").fetchone()['id']
    app = create_app(db.settings, stub)
    app.dependency_overrides[local_profile] = lambda: {'id': other}
    with TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}) as foreign:
        assert events(foreign)['total'] == 0
        assert state(foreign, at)['items'] == []
        assert foreign.get(BASE + '/items/' + a['id']).status_code == 404
    assert erase(client, a).status_code == 204
    assert client.get(BASE + '/items/' + a['id']).status_code == 404
    for data in (state(client, at), events(client), client.get(BASE + '/items/' + b['id']).json()):
        raw = json.dumps(data, ensure_ascii=False)
        assert a['id'] not in raw and 'Удаляемое уникальное содержание' not in raw and 'Удаляемое основание' not in raw
    assert not value(state(client, at), b['id'])['links']


def test_missing_revision_is_not_guessed(client, db):
    a = item(client)
    first = events(client)['events'][0]['at']
    a = edit(client, a, content='Удалённая версия').json()
    middle = events(client)['events'][0]['at']
    a = edit(client, a, content='Сохранённая версия').json()
    with db.connect() as conn:
        conn.execute('DELETE FROM portrait_history WHERE item_id=%s AND version=2', (a['id'],))
    assert not events(client)['complete']
    assert value(state(client, first), a['id'])['content'] == 'Вымышленная позиция'
    assert state(client, middle)['items'] == []
    latest = history(client, a)[0]['changed_at']
    assert value(state(client, latest), a['id'])['content'] == 'Сохранённая версия'


def test_deleted_interview_cannot_be_read_through_retrospective(local, model):
    independent = item(local, content='Независимая позиция')
    path, _ = start(local)
    model.overrides['analyst'] = lambda data: propose(data, target_id=independent['id'], target_version=independent['version'])
    assert send(local, path, 'Я считаю, что это уникальное удаляемое утверждение.').status_code == 200
    candidate, = local.get(path + '/candidates').json()
    accepted = review_candidate(local, path, candidate, content='Производная позиция', origin='hypothesis')
    assert accepted.status_code == 200, accepted.text
    at = events(local)['events'][0]['at']
    assert 'Производная позиция' in json.dumps(state(local, at), ensure_ascii=False)
    assert local.delete(path).status_code == 204
    for data in (state(local, at), events(local), local.get(BASE + '/items/' + independent['id']).json()):
        raw = json.dumps(data, ensure_ascii=False)
        assert 'Производная позиция' not in raw and 'Уникальное удаляемое утверждение' not in raw
    assert not events(local)['complete']


def test_deleted_last_owner_of_shared_basis_cannot_leak_through_old_versions(client):
    a = item(client, content='Удаляемая карточка', sources=[{'kind': 'manual', 'text': 'Уникальное удаляемое основание'}])
    b = item(client, content='Независимая карточка', sources=[{'kind': 'existing', 'source_id': a['sources'][0]['id']}])
    at = events(client)['events'][0]['at']
    b = edit(client, b, sources=[]).json()
    assert erase(client, a).status_code == 204
    for data in (state(client, at), events(client), client.get(BASE + '/items/' + b['id']).json()):
        assert 'Уникальное удаляемое основание' not in json.dumps(data, ensure_ascii=False)
    assert get(client, b)['content'] == 'Независимая карточка'
