from .db import lock_owner
from .errors import Problem


def connection_row(conn, owner, item):
    row = conn.execute("SELECT * FROM book_connections WHERE owner_id=%s AND id=%s", (owner, item)).fetchone()
    if not row:
        raise Problem("not_found")
    row.pop("owner_id")
    return row


def detail(conn, owner, item):
    row = connection_row(conn, owner, item)
    row["books"] = conn.execute("""SELECT p.id,p.book_id,p.position,b.title,b.status,
        coalesce(b.status='ready',false) AS available FROM book_connection_books p
        LEFT JOIN books b ON (b.owner_id,b.id)=(p.owner_id,p.book_id)
        WHERE p.owner_id=%s AND p.connection_id=%s ORDER BY p.position""", (owner, item)).fetchall()
    row["fragments"] = conn.execute("""SELECT f.id,f.position_id,f.book_id,f.section_id,f.offset_char,
        s.heading,s.page_number,s.position AS section_position,b.title AS book_title,
        CASE WHEN b.status='ready' THEN substring(s.content FROM f.offset_char+1 FOR 3000) END AS text
        FROM book_connection_fragments f JOIN book_sections s
          ON (s.owner_id,s.book_id,s.id)=(f.owner_id,f.book_id,f.section_id)
        JOIN books b ON (b.owner_id,b.id)=(f.owner_id,f.book_id)
        WHERE f.owner_id=%s AND f.connection_id=%s ORDER BY f.book_id,f.offset_char,f.id""", (owner, item)).fetchall()
    for f in row["fragments"]:
        f["available"] = bool(f["text"] and f["text"].strip())
    available_books = {f["book_id"] for f in row["fragments"] if f["available"]}
    row["available_source_books"] = len(available_books)
    row["missing_sources"] = [b["id"] for b in row["books"] if b["book_id"] not in available_books]
    return row


def get(db, owner, item):
    with db.connect() as conn:
        return detail(conn, owner, item)


def listing(db, owner, query=""):
    with db.connect() as conn:
        return conn.execute("""SELECT c.id,c.topic,c.status,c.version,c.updated_at,
            coalesce((SELECT jsonb_agg(b.title ORDER BY p.position) FROM book_connection_books p
                LEFT JOIN books b ON (b.owner_id,b.id)=(p.owner_id,p.book_id)
                WHERE p.owner_id=c.owner_id AND p.connection_id=c.id),'[]'::jsonb) AS book_titles
            FROM book_connections c WHERE c.owner_id=%s AND
            strpos(knowledge_fold(c.topic || ' ' || c.similarities || ' ' || c.differences || ' ' || c.interpretation),
                   knowledge_fold(%s))>0 ORDER BY c.updated_at DESC,c.id""", (owner, query[:200])).fetchall()


def available_books(db, owner):
    with db.connect() as conn:
        return conn.execute("""SELECT b.id,b.title,b.author,
            (SELECT jsonb_build_object('summary',w.result->'summary','themes',w.result->'themes',
                 'claims',coalesce((SELECT jsonb_agg(claim) FROM jsonb_array_elements(w.result->'claims') claim
                    WHERE claim->>'kind' IN ('thesis','argument','objection','theme','concept')), '[]'::jsonb))
             FROM work_runs w WHERE w.owner_id=b.owner_id AND w.book_id=b.id AND w.status='ready'
             ORDER BY w.version DESC LIMIT 1) AS model,
            coalesce((SELECT jsonb_agg(x ORDER BY x->>'name') FROM (
                SELECT DISTINCT jsonb_build_object('name',n.name,'kind',n.kind,'description',n.description) AS x
                FROM knowledge_nodes n JOIN knowledge_sources s ON (s.owner_id,s.node_id)=(n.owner_id,n.id)
                JOIN book_sections sec ON (sec.owner_id,sec.id)=(s.owner_id,s.book_section_id)
                WHERE n.owner_id=b.owner_id AND sec.book_id=b.id AND n.status='confirmed'
            ) entries), '[]'::jsonb) AS knowledge
            FROM books b WHERE b.owner_id=%s AND b.status='ready' ORDER BY b.title,b.id""", (owner,)).fetchall()


def fragments(db, owner, book, query="", offset=0):
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM books WHERE owner_id=%s AND id=%s AND status='ready'", (owner, book)).fetchone():
            raise Problem("not_found")
        rows = conn.execute("""SELECT s.id AS section_id,p.pos AS offset_char,s.heading,s.page_number,
            s.position AS section_position,substring(s.content FROM p.pos+1 FOR 3000) AS text
            FROM book_sections s CROSS JOIN LATERAL generate_series(0,char_length(s.content)-1,3000) p(pos)
            WHERE s.owner_id=%s AND s.book_id=%s AND btrim(substring(s.content FROM p.pos+1 FOR 3000))<>''
              AND strpos(knowledge_fold(substring(s.content FROM p.pos+1 FOR 3000)),knowledge_fold(%s))>0
            ORDER BY s.position,p.pos LIMIT 31 OFFSET %s""", (owner, book, query[:200], offset)).fetchall()
        return {"items": rows[:30], "next_offset": offset + 30 if len(rows) > 30 else None}


def validate_selection(conn, owner, fields):
    for book in sorted(fields.book_ids):
        if not conn.execute("SELECT 1 FROM books WHERE owner_id=%s AND id=%s AND status='ready' FOR SHARE", (owner, book)).fetchone():
            raise Problem("connection_book")
    for f in fields.fragments:
        row = conn.execute("""SELECT btrim(substring(content FROM %s+1 FOR 3000)) <> '' AS valid
            FROM book_sections WHERE owner_id=%s AND book_id=%s AND id=%s AND char_length(content)>%s FOR SHARE""",
            (f.offset_char, owner, f.book_id, f.section_id, f.offset_char)).fetchone()
        if not row or not row["valid"]:
            raise Problem("connection_fragment")


def save(db, owner, fields, item=None):
    with db.connect() as conn:
        lock_owner(conn, owner)
        if item:
            row = connection_row(conn, owner, item)
            if row["version"] != fields.version:
                raise Problem("connection_version", current_version=row["version"])
        validate_selection(conn, owner, fields)
        values = (fields.topic, fields.similarities, fields.differences, fields.interpretation, fields.limitations)
        if item:
            conn.execute("""UPDATE book_connections SET topic=%s,similarities=%s,differences=%s,interpretation=%s,
                limitations=%s,status='draft',sources_changed=false,version=version+1,updated_at=clock_timestamp() WHERE owner_id=%s AND id=%s""",
                (*values, owner, item))
            conn.execute("DELETE FROM book_connection_books WHERE owner_id=%s AND connection_id=%s", (owner, item))
        else:
            item = conn.execute("""INSERT INTO book_connections(owner_id,topic,similarities,differences,interpretation,limitations)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""", (owner, *values)).fetchone()["id"]
        positions = {}
        for index, book in enumerate(fields.book_ids):
            positions[book] = conn.execute("""INSERT INTO book_connection_books(owner_id,connection_id,book_id,position)
                VALUES (%s,%s,%s,%s) RETURNING id""", (owner, item, book, index)).fetchone()["id"]
        for f in fields.fragments:
            conn.execute("""INSERT INTO book_connection_fragments(owner_id,connection_id,position_id,book_id,section_id,offset_char)
                VALUES (%s,%s,%s,%s,%s,%s)""", (owner, item, positions[f.book_id], f.book_id, f.section_id, f.offset_char))
        return detail(conn, owner, item)


def confirm(db, owner, item, fields):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = detail(conn, owner, item)
        # Serialize confirmation with book/section changes and re-read their effects.
        for book in sorted(b["book_id"] for b in row["books"] if b["book_id"]):
            conn.execute("SELECT id FROM books WHERE owner_id=%s AND id=%s FOR SHARE", (owner, book))
        for section in sorted({f["section_id"] for f in row["fragments"]}):
            conn.execute("SELECT id FROM book_sections WHERE owner_id=%s AND id=%s FOR SHARE", (owner, section))
        row = detail(conn, owner, item)
        if row["version"] != fields.version:
            raise Problem("connection_version", current_version=row["version"])
        if not fields.reviewed or row["available_source_books"] < 2 or any(not b["available"] for b in row["books"]):
            raise Problem("connection_sources_required")
        if not row["interpretation"] or not any(row[k] for k in ("similarities", "differences", "limitations")):
            raise Problem("connection_interpretation_required")
        if row["status"] != "confirmed":
            conn.execute("""UPDATE book_connections SET status='confirmed',sources_changed=false,version=version+1,updated_at=clock_timestamp()
                WHERE owner_id=%s AND id=%s""", (owner, item))
        return detail(conn, owner, item)


def deletion_preview(db, owner, item):
    row = get(db, owner, item)
    return {"version": row["version"], "book_count": len(row["books"]), "fragment_count": len(row["fragments"])}


def remove(db, owner, item, version):
    with db.connect() as conn:
        lock_owner(conn, owner)
        row = connection_row(conn, owner, item)
        if row["version"] != version:
            raise Problem("connection_version", current_version=row["version"])
        deleted = conn.execute("DELETE FROM book_connections WHERE owner_id=%s AND id=%s AND version=%s", (owner, item, version))
        if not deleted.rowcount:
            raise Problem("connection_version")


def book_impact(db, owner, book):
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM books WHERE owner_id=%s AND id=%s", (owner, book)).fetchone():
            raise Problem("not_found")
        return conn.execute("""SELECT c.id,c.topic,c.status FROM book_connections c JOIN book_connection_books p
            ON (p.owner_id,p.connection_id)=(c.owner_id,c.id) WHERE p.owner_id=%s AND p.book_id=%s
            ORDER BY c.topic,c.id""", (owner, book)).fetchall()
