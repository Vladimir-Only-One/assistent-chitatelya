"""Read-only views over retained portrait history. Deletion takes precedence."""
from collections import defaultdict
from datetime import datetime, timezone

from . import portrait
from .errors import Problem


def timeline(conn, owner):
    rows = conn.execute("""SELECT item_id,version,action,changed_at,
        previous->'links' AS before_links,current->'links' AS after_links
        FROM portrait_history WHERE owner_id=%s ORDER BY changed_at,item_id,version""", (owner,)).fetchall()
    groups = {}
    for row in rows:
        # A link change is recorded on both endpoints in one transaction. Use the
        # later timestamp for both records so a cut cannot expose half a link.
        before = {link['id'] for link in row['before_links'] or []}
        after = {link['id'] for link in row['after_links'] or []}
        delta = (after - before if row['action'] == 'link_added' else
                 before - after if row['action'] == 'link_removed' else set())
        key = (row['action'], next(iter(delta))) if len(delta) == 1 else (row['item_id'], row['version'])
        groups.setdefault(key, []).append(row)
    events = []
    for group in groups.values():
        at = max(row['changed_at'] for row in group)
        events.append({'at': at, 'action': group[0]['action'],
                       'items': [{'id': row['item_id'], 'version': row['version']} for row in group]})
    return sorted(events, key=lambda e: (e['at'], str(e['items'][0]['id'])), reverse=True)


def completeness(conn, owner):
    return not conn.execute("""SELECT 1 FROM portrait_items p LEFT JOIN (
        SELECT item_id,count(*) AS n,max(version) AS last FROM portrait_history
        WHERE owner_id=%s GROUP BY item_id) h ON h.item_id=p.id
        WHERE p.owner_id=%s AND (coalesce(h.n,0)<>p.version OR coalesce(h.last,0)<>p.version)
        LIMIT 1""", (owner, owner)).fetchone()


def sanitize(conn, owner, values):
    """Resolve references against currently accessible records in this snapshot."""
    present = {str(r['id']) for r in conn.execute('SELECT id FROM portrait_items WHERE owner_id=%s', (owner,))}
    topics = {str(r['id']) for r in conn.execute('SELECT id FROM interest_topics WHERE owner_id IS NULL OR owner_id=%s', (owner,))}
    ids = {s['message_id'] for value in values if value for s in value['sources'] if s.get('message_id')}
    messages = {}
    if ids:
        messages = {str(r['id']): r for r in conn.execute("""SELECT id,dialog_id,left(content,400) AS excerpt
            FROM messages WHERE owner_id=%s AND id=ANY(%s::uuid[])""", (owner, list(ids)))}
    result = []
    for value in values:
        if value is None:
            result.append(None)
            continue
        links = [link for link in value['links'] if link['from_id'] in present and link['to_id'] in present]
        sources = []
        for source in value['sources']:
            source = dict(source)
            message = messages.get(source.get('message_id'))
            if source['kind'] == 'message':
                source.update(message_id=source.get('message_id') if message else None,
                              dialog_id=str(message['dialog_id']) if message else None,
                              excerpt=message['excerpt'] if message else None)
            sources.append(source)
        result.append({**value, 'topic_id': value.get('topic_id') if value.get('topic_id') in topics else None,
                       'links': links, 'sources': sources,
                       'redacted_links': value.get('redacted_links', False) or len(links) != len(value['links'])})
    return result


def events(conn, owner, offset, limit, action=None):
    rows = timeline(conn, owner)
    if action:
        rows = [row for row in rows if row['action'] == action]
    return {'events': rows[offset:offset + limit], 'total': len(rows), 'complete': completeness(conn, owner)}


def state(conn, owner, at: datetime):
    if at > datetime.now(timezone.utc):
        raise Problem('invalid_request')
    events = timeline(conn, owner)
    versions = {}
    recorded = defaultdict(list)
    for event in reversed(events):
        for item in event['items']:
            recorded[item['id']].append((item['version'], event['at']))
            if event['at'] <= at:
                versions[item['id']] = max(versions.get(item['id'], 0), item['version'])
    current = {row['id']: row['version'] for row in conn.execute(
        'SELECT id,version FROM portrait_items WHERE owner_id=%s', (owner,))}
    # A missing revision has no trustworthy timestamp. Do not present an older
    # snapshot as the state during an interval that may contain that revision.
    for item_id, version in list(versions.items()):
        times = dict(recorded[item_id])
        next_versions = [v for v in times if v > version]
        next_version = min(next_versions) if next_versions else current.get(item_id, version) + 1
        if next_version > version + 1 and at > times[version]:
            del versions[item_id]
    rows = conn.execute("""SELECT h.item_id,h.version,h.changed_at,h.current FROM portrait_history h
        JOIN unnest(%s::uuid[],%s::int[]) AS v(id,version) ON (h.item_id,h.version)=(v.id,v.version)
        WHERE h.owner_id=%s ORDER BY h.item_id""", (list(versions), list(versions.values()), owner)).fetchall()
    values = sanitize(conn, owner, [row['current'] for row in rows])
    # A relationship is visible only when both endpoint snapshots contain it.
    links_by_item = {str(row['item_id']): {link['id'] for link in value['links']} for row, value in zip(rows, values)}
    items = []
    for row, value in zip(rows, values):
        links = [link for link in value['links'] if all(link['id'] in links_by_item.get(endpoint, set())
                 for endpoint in (link['from_id'], link['to_id']))]
        items.append({'id': row['item_id'], 'version': row['version'], 'changed_at': row['changed_at'],
                      'value': {**value, 'links': links}})
    return {'at': at, 'items': items, 'complete': completeness(conn, owner)}


def item_history(conn, owner, item_id):
    rows = portrait.history(conn, owner, item_id)
    values = sanitize(conn, owner, [value for row in rows for value in (row['previous'], row['current'])])
    return [{**row, 'previous': values[2*i], 'current': values[2*i+1]} for i, row in enumerate(rows)]
