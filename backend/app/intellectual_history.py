"""Read-only comparison and chronology over currently accessible records."""
from . import books, discussion, portrait_retrospective as retrospective, reading, work_analysis as work
from .errors import Problem


def essay(conn, owner, book, identity):
    if books.book_row(conn, owner, book)['status'] != 'ready':
        raise Problem('not_found')
    row = reading.row_for(conn, owner, book, identity)
    if row['status'] != 'ready' or not row['result']:
        raise Problem('conflict')
    return reading.public(conn, row)


def references(conn, owner, book, row):
    run = work.run_row(conn, owner, book, row['run_id'])
    sections = {str(s['id']): s['content'] for s in work.sections(conn, owner, book)}
    chunks = {}
    for chunk in work.chunk_rows(conn, run):
        section = str(chunk['section_id'])
        start, end = chunk['start_char'], chunk['end_char']
        text = sections.get(section)
        if text is not None and 0 <= start < end <= len(text) and text[start:end] == chunk['content']:
            chunks[str(chunk['id'])] = {'id': chunk['id'], 'section_id': chunk['section_id'],
                'start': start, 'end': end, 'text_hash': run['text_hash']}
    return chunks


def comparison(db, owner, book, left_id, right_id):
    if left_id == right_id:
        raise Problem('invalid_request')
    with db.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        left, right = (essay(conn, owner, book, identity) for identity in (left_id, right_id))
        runs = [work.run_row(conn, owner, book, row['run_id']) for row in (left, right)]
        compatible = runs[0]['text_hash'] == runs[1]['text_hash']
        maps = [references(conn, owner, book, row) for row in (left, right)]
        sides = []
        for row, chunks in zip((left, right), maps):
            paragraphs = []
            for p in row['result']['paragraphs']:
                paragraphs.append({'text': p['text'], 'sources': [chunks[str(i)] for i in p['sources'] if str(i) in chunks],
                                   'unavailable': any(str(i) not in chunks for i in p['sources'])})
            notes = []
            context = {(str(c['id']), c['version']): c for c in row['context']}
            for n in row['result']['notes']:
                key = (str(n['context_id']), n['context_version'])
                notes.append({**n, 'source': chunks.get(str(n['chunk_id'])), 'context': context.get(key)})
            sides.append({'id': row['id'], 'created_at': row['created_at'], 'settings': row['settings'],
                'historical_at': row['historical_at'], 'history_complete': row['history_complete'],
                'context': row['context'], 'paragraphs': paragraphs, 'notes': notes,
                'short_source': row['result'].get('short_source', False)})
        # Compare verified coordinates, including overlap between different chunk boundaries.
        overlaps = []
        if compatible:
            for i, lp in enumerate(sides[0]['paragraphs']):
                for j, rp in enumerate(sides[1]['paragraphs']):
                    for a in lp['sources']:
                        for b in rp['sources']:
                            start, end = max(a['start'], b['start']), min(a['end'], b['end'])
                            if a['section_id'] == b['section_id'] and start < end:
                                overlaps.append({'left': i, 'right': j, 'section_id': a['section_id'],
                                                 'start': start, 'end': end})
        context_by_id = [{str(c['id']): c for c in side['context']} for side in sides]
        context_comparison = [{'id': key, 'left': context_by_id[0].get(key), 'right': context_by_id[1].get(key)}
                              for key in sorted(context_by_id[0].keys() | context_by_id[1].keys())]
        source_comparison = []
        for side_index, side in enumerate(sides):
            refs = {}
            for p in side['paragraphs']:
                for ref in p['sources']:
                    refs[str(ref['id'])] = ref
            for note in side['notes']:
                if note['source']:
                    refs[str(note['source']['id'])] = note['source']
            other = []
            for p in sides[1-side_index]['paragraphs']:
                other.extend(p['sources'])
            other.extend(n['source'] for n in sides[1-side_index]['notes'] if n['source'])
            for ref in refs.values():
                shared = compatible and any(ref['section_id'] == b['section_id'] and
                    max(ref['start'], b['start']) < min(ref['end'], b['end']) for b in other)
                source_comparison.append({'side': side_index, 'source': ref, 'shared': shared})
        return {'book_id': book, 'compatible': compatible, 'different_runs': left['run_id'] != right['run_id'],
                'left': sides[0], 'right': sides[1], 'overlaps': overlaps,
                'context_comparison': context_comparison, 'source_comparison': source_comparison,
                'note_kinds': {'common': sorted({n['kind'] for n in sides[0]['notes']} & {n['kind'] for n in sides[1]['notes']}),
                    'left_only': sorted({n['kind'] for n in sides[0]['notes']} - {n['kind'] for n in sides[1]['notes']}),
                    'right_only': sorted({n['kind'] for n in sides[1]['notes']} - {n['kind'] for n in sides[0]['notes']})}}


EVENTS = """
 SELECT 'portrait'::text AS kind,h.item_id AS id,h.changed_at AS at,h.version,
        NULL::uuid AS book_id,NULL::uuid AS essay_id,p.content AS title,NULL::text AS status,NULL::uuid AS session_id
 FROM portrait_history h JOIN portrait_items p ON (p.owner_id,p.id)=(h.owner_id,h.item_id)
 WHERE h.owner_id=%s
 UNION ALL
 SELECT 'reading',e.id,e.created_at,1,e.book_id,e.id,b.title,e.status,NULL::uuid
 FROM reading_essays e JOIN books b ON (b.owner_id,b.id)=(e.owner_id,e.book_id)
 WHERE e.owner_id=%s AND e.status='ready' AND e.result IS NOT NULL AND b.status='ready'
 UNION ALL
 SELECT r.kind,r.id,r.updated_at,r.version,e.book_id,e.id,b.title,r.status,NULL::uuid
 FROM reading_reflections r JOIN reading_essays e ON (e.owner_id,e.id)=(r.owner_id,r.essay_id)
 JOIN books b ON (b.owner_id,b.id)=(e.owner_id,e.book_id)
 WHERE r.owner_id=%s AND e.status='ready' AND b.status='ready'
 UNION ALL
 SELECT 'conversation_' || r.kind,r.id,r.created_at,1,NULL::uuid,NULL::uuid,r.content,NULL::text,r.session_id
 FROM interview_reflections r JOIN interview_sessions s ON (s.owner_id,s.id)=(r.owner_id,r.session_id)
 WHERE r.owner_id=%s AND s.mode='free'
"""


def timeline(db, owner, kind, start, end, offset, limit):
    if start and end and start > end:
        raise Problem('invalid_request')
    with db.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        params = (owner, owner, owner, owner, kind, kind, start, start, end, end)
        filtered = ' FROM (' + EVENTS + """) q WHERE (%s::text IS NULL OR kind=%s)
            AND (%s::timestamptz IS NULL OR at >= %s) AND (%s::timestamptz IS NULL OR at <= %s)"""
        total = conn.execute('SELECT count(*) AS n' + filtered, params).fetchone()['n']
        rows = conn.execute('SELECT *' + filtered + ' ORDER BY at DESC,kind,id,version DESC LIMIT %s OFFSET %s',
                            (*params, limit, offset)).fetchall()
        # Resolve only the retained versions on this page, in a single batch.
        portrait_rows = [row for row in rows if row['kind'] == 'portrait']
        snapshots = {}
        if portrait_rows:
            versions = conn.execute("""SELECT h.item_id,h.version,h.action,h.current FROM portrait_history h
                JOIN unnest(%s::uuid[],%s::int[]) AS selected(id,version)
                ON (h.item_id,h.version)=(selected.id,selected.version) WHERE h.owner_id=%s""",
                ([r['id'] for r in portrait_rows], [r['version'] for r in portrait_rows], owner)).fetchall()
            values = retrospective.sanitize(conn, owner, [v['current'] for v in versions])
            snapshots = {(v['item_id'], v['version']): (v['action'], value) for v, value in zip(versions, values)}
        for row in rows:
            if row['kind'] == 'portrait':
                action, value = snapshots.get((row['id'], row['version']), (None, None))
                row['title'] = value['content'] if value else 'Версия портрета'
                row['action'] = action
            row['title'] = row['title'][:160]
        return {'events': rows, 'total': total, 'complete': retrospective.completeness(conn, owner)}


def portrait_version(conn, owner, identity, version):
    row = conn.execute("""SELECT version,actor_id,action,reason,previous,current,changed_at
        FROM portrait_history WHERE owner_id=%s AND item_id=%s AND version=%s""",
        (owner, identity, version)).fetchone()
    if not row:
        return None
    previous, current = retrospective.sanitize(conn, owner, [row['previous'], row['current']])
    return {**row, 'previous': previous, 'current': current}


def event_detail(db, owner, kind, identity, version):
    with db.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        if kind == 'portrait':
            value = portrait_version(conn, owner, identity, version)
            if not value:
                raise Problem('not_found')
            return {'kind': kind, 'id': identity, 'value': value}
        if kind == 'reading':
            row = conn.execute('SELECT book_id FROM reading_essays WHERE owner_id=%s AND id=%s',
                               (owner, identity)).fetchone()
            if not row:
                raise Problem('not_found')
            value = essay(conn, owner, row['book_id'], identity)
        elif kind in ('conversation_question', 'conversation_reflection'):
            value = conn.execute("""SELECT r.id,r.session_id,r.kind,r.content,r.created_at FROM interview_reflections r
                JOIN interview_sessions s ON (s.owner_id,s.id)=(r.owner_id,r.session_id)
                WHERE r.owner_id=%s AND r.id=%s AND s.mode='free'""", (owner, identity)).fetchone()
            if not value or 'conversation_' + value['kind'] != kind:
                raise Problem('not_found')
        else:
            value = discussion.reflection_row(conn, owner, identity)
            if value['kind'] != kind or books.book_row(conn, owner, value['book_id'])['status'] != 'ready':
                raise Problem('not_found')
        return {'kind': kind, 'id': identity, 'value': value}
