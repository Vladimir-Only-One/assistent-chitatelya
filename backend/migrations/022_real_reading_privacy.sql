ALTER TABLE book_sections ADD UNIQUE (owner_id, book_id, id);

CREATE TABLE real_reading_previews (
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    id uuid NOT NULL,
    book_id uuid NOT NULL,
    selection jsonb NOT NULL,
    payload jsonb NOT NULL,
    digest text NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    state text NOT NULL CHECK (state IN ('prepared','confirmed','revoked')),
    PRIMARY KEY (owner_id,id),
    FOREIGN KEY (owner_id,book_id) REFERENCES books(owner_id,id) ON DELETE CASCADE
);
CREATE TABLE real_reading_preview_items (
    owner_id uuid NOT NULL,
    preview_id uuid NOT NULL,
    item_id uuid NOT NULL,
    PRIMARY KEY (owner_id,preview_id,item_id),
    FOREIGN KEY (owner_id,preview_id) REFERENCES real_reading_previews(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,item_id) REFERENCES portrait_items(owner_id,id) ON DELETE CASCADE
);
CREATE TABLE real_reading_preview_sections (
    owner_id uuid NOT NULL,
    preview_id uuid NOT NULL,
    book_id uuid NOT NULL,
    section_id uuid NOT NULL,
    PRIMARY KEY (owner_id,preview_id,section_id),
    FOREIGN KEY (owner_id,preview_id) REFERENCES real_reading_previews(owner_id,id) ON DELETE CASCADE,
    FOREIGN KEY (owner_id,book_id,section_id) REFERENCES book_sections(owner_id,book_id,id) ON DELETE CASCADE
);
CREATE FUNCTION real_preview_delete_for_item() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM real_reading_previews p USING real_reading_preview_items i
    WHERE (p.owner_id,p.id)=(i.owner_id,i.preview_id) AND (i.owner_id,i.item_id)=(OLD.owner_id,OLD.id);
    RETURN OLD;
END $$;
CREATE TRIGGER real_preview_item_delete BEFORE DELETE ON portrait_items
FOR EACH ROW EXECUTE FUNCTION real_preview_delete_for_item();
CREATE FUNCTION real_preview_delete_for_section() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM real_reading_previews p USING real_reading_preview_sections s
    WHERE (p.owner_id,p.id)=(s.owner_id,s.preview_id)
      AND (s.owner_id,s.book_id,s.section_id)=(OLD.owner_id,OLD.book_id,OLD.id);
    RETURN OLD;
END $$;
CREATE TRIGGER real_preview_section_delete BEFORE DELETE ON book_sections
FOR EACH ROW EXECUTE FUNCTION real_preview_delete_for_section();

CREATE FUNCTION real_preview_redact_for_item() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.version <> OLD.version THEN
        UPDATE real_reading_previews p SET payload=jsonb_build_object(
            'policy_version',p.payload->'policy_version','price_version',p.payload->'price_version')
        FROM real_reading_preview_items i WHERE (p.owner_id,p.id)=(i.owner_id,i.preview_id)
          AND (i.owner_id,i.item_id)=(OLD.owner_id,OLD.id);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER real_preview_item_update AFTER UPDATE ON portrait_items
FOR EACH ROW EXECUTE FUNCTION real_preview_redact_for_item();
CREATE FUNCTION real_preview_redact_for_book() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.version <> OLD.version OR NEW.status <> OLD.status THEN
        UPDATE real_reading_previews SET payload=jsonb_build_object(
            'policy_version',payload->'policy_version','price_version',payload->'price_version')
        WHERE (owner_id,book_id)=(OLD.owner_id,OLD.id);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER real_preview_book_update AFTER UPDATE ON books
FOR EACH ROW EXECUTE FUNCTION real_preview_redact_for_book();
