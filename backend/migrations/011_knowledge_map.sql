-- The local database can use the C locale, where lower() does not fold Cyrillic.
CREATE FUNCTION knowledge_fold(value text) RETURNS text LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT translate(lower(value COLLATE "C"),
        'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯЄІЇҐ',
        'абвгдеёжзийклмнопрстуфхцчшщъыьэюяєіїґ')
$$;

ALTER TABLE book_sections ADD CONSTRAINT book_sections_owner_id_key UNIQUE (owner_id,id);
ALTER TABLE reading_reflections ADD CONSTRAINT reading_reflections_owner_id_key UNIQUE (owner_id,id);
ALTER TABLE interview_reflections ADD CONSTRAINT interview_reflections_owner_id_key UNIQUE (owner_id,id);

CREATE TABLE knowledge_nodes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('concept','question')),
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    description text NOT NULL DEFAULT '' CHECK (char_length(description) <= 2000),
    status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','confirmed')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id,id)
);
CREATE UNIQUE INDEX knowledge_node_name_idx ON knowledge_nodes(owner_id,kind,knowledge_fold(btrim(name)));

CREATE TABLE knowledge_edges (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    from_id uuid NOT NULL,
    to_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('relates','supports','contradicts','clarifies','asks')),
    explanation text NOT NULL CHECK (char_length(btrim(explanation)) BETWEEN 1 AND 2000),
    status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','confirmed')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (from_id <> to_id),
    UNIQUE (owner_id,id),
    UNIQUE (owner_id,from_id,to_id,kind),
    FOREIGN KEY (owner_id,from_id) REFERENCES knowledge_nodes(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,to_id) REFERENCES knowledge_nodes(owner_id,id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX knowledge_symmetric_edge_idx ON knowledge_edges
    (owner_id,least(from_id,to_id),greatest(from_id,to_id),kind) WHERE kind IN ('relates','contradicts');

CREATE TABLE knowledge_sources (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    node_id uuid,
    edge_id uuid,
    source_type text NOT NULL CHECK (source_type IN ('book_fragment','reading_reflection','conversation_reflection')),
    source_id uuid NOT NULL,
    book_section_id uuid,
    book_offset integer,
    reading_id uuid,
    reflection_id uuid,
    CHECK ((node_id IS NOT NULL)::int + (edge_id IS NOT NULL)::int = 1),
    CHECK ((source_type='book_fragment' AND book_section_id IS NOT NULL AND book_offset IS NOT NULL
            AND book_offset >= 0 AND book_offset % 3000=0
            AND source_id=md5(book_section_id::text || ':' || book_offset::text)::uuid AND reading_id IS NULL AND reflection_id IS NULL)
        OR (source_type='reading_reflection' AND reading_id IS NOT NULL AND source_id=reading_id AND book_section_id IS NULL AND book_offset IS NULL AND reflection_id IS NULL)
        OR (source_type='conversation_reflection' AND reflection_id IS NOT NULL AND source_id=reflection_id AND book_section_id IS NULL AND book_offset IS NULL AND reading_id IS NULL)),
    FOREIGN KEY (owner_id,node_id) REFERENCES knowledge_nodes(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,edge_id) REFERENCES knowledge_edges(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,book_section_id) REFERENCES book_sections(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,reading_id) REFERENCES reading_reflections(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,reflection_id) REFERENCES interview_reflections(owner_id,id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX knowledge_source_unique ON knowledge_sources
    (owner_id,coalesce(node_id,edge_id),source_type,source_id);

CREATE VIEW knowledge_available_sources AS
    SELECT s.owner_id,'book_fragment'::text AS source_type,md5(s.id::text || ':' || p.pos::text)::uuid AS source_id,
           b.title AS title,substring(s.content FROM p.pos+1 FOR 3000) AS text,
           b.id AS book_id,s.id AS section_id,p.pos AS offset_char,NULL::uuid AS essay_id,
           NULL::uuid AS session_id,NULL::uuid AS record_id
    FROM book_sections s JOIN books b ON (b.owner_id,b.id)=(s.owner_id,s.book_id)
    CROSS JOIN LATERAL generate_series(0,char_length(s.content)-1,3000) AS p(pos)
    WHERE b.status='ready' AND btrim(substring(s.content FROM p.pos+1 FOR 3000)) <> ''
    UNION ALL
    SELECT r.owner_id,'reading_reflection',r.id,b.title,r.content,b.id,NULL::uuid,NULL::integer,e.id,r.session_id,r.id
    FROM reading_reflections r JOIN reading_essays e ON (e.owner_id,e.id)=(r.owner_id,r.essay_id)
    JOIN books b ON (b.owner_id,b.id)=(e.owner_id,e.book_id)
    UNION ALL
    SELECT r.owner_id,'conversation_reflection',r.id,coalesce(s.goal,'Свободная беседа'),r.content,
           NULL::uuid,NULL::uuid,NULL::integer,NULL::uuid,s.id,r.id
    FROM interview_reflections r JOIN interview_sessions s ON (s.owner_id,s.id)=(r.owner_id,r.session_id)
    WHERE s.mode='free';

CREATE FUNCTION knowledge_node_changed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status='confirmed' AND (NEW.status <> 'confirmed' OR NEW.name <> OLD.name
       OR NEW.description <> OLD.description OR NEW.kind <> OLD.kind) THEN
        UPDATE knowledge_edges SET status='draft',version=version+1,updated_at=clock_timestamp()
        WHERE owner_id=OLD.owner_id AND (from_id=OLD.id OR to_id=OLD.id) AND status='confirmed';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER knowledge_node_update AFTER UPDATE ON knowledge_nodes
    FOR EACH ROW EXECUTE FUNCTION knowledge_node_changed();

CREATE FUNCTION knowledge_invalidate_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source_kind text;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF NEW.content IS NOT DISTINCT FROM OLD.content THEN RETURN NEW; END IF;
    END IF;
    source_kind := CASE TG_TABLE_NAME WHEN 'book_sections' THEN 'book_fragment'
        WHEN 'reading_reflections' THEN 'reading_reflection' ELSE 'conversation_reflection' END;
    UPDATE knowledge_nodes n SET status='draft',version=version+1,updated_at=clock_timestamp()
    WHERE n.owner_id=OLD.owner_id AND n.status='confirmed' AND EXISTS (
        SELECT 1 FROM knowledge_sources s WHERE s.owner_id=n.owner_id AND s.node_id=n.id
          AND s.source_type=source_kind AND (s.source_id=OLD.id OR s.book_section_id=OLD.id));
    UPDATE knowledge_edges e SET status='draft',version=version+1,updated_at=clock_timestamp()
    WHERE e.owner_id=OLD.owner_id AND e.status='confirmed' AND EXISTS (
        SELECT 1 FROM knowledge_sources s WHERE s.owner_id=e.owner_id AND s.edge_id=e.id
          AND s.source_type=source_kind AND (s.source_id=OLD.id OR s.book_section_id=OLD.id));
    IF TG_OP='UPDATE' THEN RETURN NEW; END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER knowledge_section_delete BEFORE DELETE OR UPDATE OF content ON book_sections
    FOR EACH ROW EXECUTE FUNCTION knowledge_invalidate_source();
CREATE TRIGGER knowledge_reading_delete BEFORE DELETE OR UPDATE OF content ON reading_reflections
    FOR EACH ROW EXECUTE FUNCTION knowledge_invalidate_source();
CREATE TRIGGER knowledge_reflection_delete BEFORE DELETE OR UPDATE OF content ON interview_reflections
    FOR EACH ROW EXECUTE FUNCTION knowledge_invalidate_source();

CREATE FUNCTION knowledge_book_unavailable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status='ready' AND NEW.status<>'ready' THEN
        UPDATE knowledge_nodes n SET status='draft',version=version+1,updated_at=clock_timestamp()
        WHERE n.owner_id=OLD.owner_id AND n.status='confirmed' AND EXISTS (
            SELECT 1 FROM knowledge_sources s JOIN book_sections b
              ON (b.owner_id,b.id)=(s.owner_id,s.book_section_id)
            WHERE s.owner_id=n.owner_id AND s.node_id=n.id AND b.book_id=OLD.id);
        UPDATE knowledge_edges e SET status='draft',version=version+1,updated_at=clock_timestamp()
        WHERE e.owner_id=OLD.owner_id AND e.status='confirmed' AND EXISTS (
            SELECT 1 FROM knowledge_sources s JOIN book_sections b
              ON (b.owner_id,b.id)=(s.owner_id,s.book_section_id)
            WHERE s.owner_id=e.owner_id AND s.edge_id=e.id AND b.book_id=OLD.id);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER knowledge_book_status AFTER UPDATE OF status ON books
    FOR EACH ROW EXECUTE FUNCTION knowledge_book_unavailable();
