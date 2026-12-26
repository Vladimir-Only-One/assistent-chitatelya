CREATE TABLE book_connections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic text NOT NULL CHECK (char_length(btrim(topic)) BETWEEN 1 AND 300),
    similarities text NOT NULL DEFAULT '' CHECK (char_length(similarities) <= 4000),
    differences text NOT NULL DEFAULT '' CHECK (char_length(differences) <= 4000),
    interpretation text NOT NULL DEFAULT '' CHECK (char_length(interpretation) <= 6000),
    limitations text NOT NULL DEFAULT '' CHECK (char_length(limitations) <= 2000),
    status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','confirmed')),
    sources_changed boolean NOT NULL DEFAULT false,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id,id)
);

-- A removed book leaves an empty position, so the comparison can explain its loss.
CREATE TABLE book_connection_books (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    book_id uuid,
    position integer NOT NULL CHECK (position >= 0),
    UNIQUE (owner_id,connection_id,id),
    UNIQUE (owner_id,connection_id,book_id),
    UNIQUE (owner_id,connection_id,position),
    FOREIGN KEY (owner_id,connection_id) REFERENCES book_connections(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,book_id) REFERENCES books(owner_id,id) ON DELETE SET NULL (book_id)
);

CREATE TABLE book_connection_fragments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    position_id uuid NOT NULL,
    book_id uuid NOT NULL,
    section_id uuid NOT NULL,
    offset_char integer NOT NULL CHECK (offset_char >= 0 AND offset_char % 3000 = 0),
    UNIQUE (owner_id,connection_id,section_id,offset_char),
    FOREIGN KEY (owner_id,connection_id,position_id)
        REFERENCES book_connection_books(owner_id,connection_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,book_id,section_id)
        REFERENCES book_sections(owner_id,book_id,id) ON DELETE CASCADE
);

CREATE FUNCTION book_connection_fragment_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM book_connection_books b WHERE
        (b.owner_id,b.connection_id,b.id,b.book_id)=(NEW.owner_id,NEW.connection_id,NEW.position_id,NEW.book_id)) THEN
        RAISE EXCEPTION 'Fragment does not belong to selected book' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER book_connection_fragment_guard BEFORE INSERT OR UPDATE ON book_connection_fragments
    FOR EACH ROW EXECUTE FUNCTION book_connection_fragment_guard();

CREATE FUNCTION book_connection_source_changed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='UPDATE' AND NEW.content IS NOT DISTINCT FROM OLD.content THEN RETURN NEW; END IF;
    UPDATE book_connections c SET status='draft',sources_changed=true,version=version+1,updated_at=clock_timestamp()
    WHERE c.owner_id=OLD.owner_id AND EXISTS (SELECT 1 FROM book_connection_fragments f
        WHERE f.owner_id=c.owner_id AND f.connection_id=c.id AND f.section_id=OLD.id);
    IF TG_OP='UPDATE' THEN
        DELETE FROM book_connection_fragments WHERE owner_id=OLD.owner_id AND section_id=OLD.id;
        RETURN NEW;
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER book_connection_section_change BEFORE DELETE OR UPDATE OF content ON book_sections
    FOR EACH ROW EXECUTE FUNCTION book_connection_source_changed();

CREATE FUNCTION book_connection_book_changed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status IS DISTINCT FROM NEW.status THEN
        UPDATE book_connections c SET status='draft',sources_changed=true,version=version+1,updated_at=clock_timestamp()
        WHERE c.owner_id=OLD.owner_id AND EXISTS (SELECT 1 FROM book_connection_books b
            WHERE b.owner_id=c.owner_id AND b.connection_id=c.id AND b.book_id=OLD.id);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER book_connection_book_status AFTER UPDATE OF status ON books
    FOR EACH ROW EXECUTE FUNCTION book_connection_book_changed();

CREATE FUNCTION book_connection_position_changed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.book_id IS DISTINCT FROM NEW.book_id THEN
        UPDATE book_connections SET status='draft',sources_changed=true,version=version+1,updated_at=clock_timestamp()
        WHERE owner_id=OLD.owner_id AND id=OLD.connection_id;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER book_connection_position_change AFTER UPDATE OF book_id ON book_connection_books
    FOR EACH ROW EXECUTE FUNCTION book_connection_position_changed();
