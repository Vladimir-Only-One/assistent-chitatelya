CREATE TABLE privacy_installation (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    id uuid NOT NULL DEFAULT gen_random_uuid()
);
INSERT INTO privacy_installation DEFAULT VALUES;

-- Only identifiers enter this transactional outbox.
CREATE TABLE privacy_delete_outbox (
    transaction_id bigint NOT NULL,
    owner_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('book','section','portrait','preview','preview_revoke',
                                      'synthetic_preview','synthetic_revoke')),
    object_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (transaction_id,owner_id,kind,object_id)
);
CREATE TABLE privacy_journal_commits (batch_id uuid PRIMARY KEY);

CREATE FUNCTION privacy_capture_delete() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE k text;
BEGIN
    IF current_setting('reader.privacy_reconcile', true) = 'on' THEN
        IF TG_OP = 'UPDATE' THEN RETURN NEW; ELSE RETURN OLD; END IF;
    END IF;
    IF TG_TABLE_NAME = 'books' THEN
        IF TG_OP = 'UPDATE' AND (NEW.status <> 'deleting' OR OLD.status = 'deleting') THEN RETURN NEW; END IF;
        k := 'book';
    ELSIF TG_TABLE_NAME = 'book_sections' THEN
        IF current_setting('reader.section_reprocess', true) = 'on' THEN RETURN OLD; END IF;
        k := 'section';
    ELSIF TG_TABLE_NAME = 'portrait_items' THEN k := 'portrait';
    ELSE
        IF TG_OP = 'UPDATE' THEN
            IF NEW.state <> 'revoked' OR OLD.state = 'revoked' THEN RETURN NEW; END IF;
            k := CASE WHEN TG_TABLE_NAME='reading_privacy_previews' THEN 'synthetic_revoke'
                      ELSE 'preview_revoke' END;
        ELSE k := CASE WHEN TG_TABLE_NAME='reading_privacy_previews' THEN 'synthetic_preview'
                       ELSE 'preview' END; END IF;
    END IF;
    INSERT INTO privacy_delete_outbox(transaction_id,owner_id,kind,object_id)
    VALUES (txid_current(),OLD.owner_id,k,OLD.id) ON CONFLICT DO NOTHING;
    IF TG_OP = 'UPDATE' THEN RETURN NEW; ELSE RETURN OLD; END IF;
END $$;
CREATE TRIGGER privacy_book_delete BEFORE DELETE OR UPDATE OF status ON books
FOR EACH ROW EXECUTE FUNCTION privacy_capture_delete();
CREATE TRIGGER privacy_section_delete BEFORE DELETE ON book_sections
FOR EACH ROW EXECUTE FUNCTION privacy_capture_delete();
CREATE TRIGGER privacy_portrait_delete BEFORE DELETE ON portrait_items
FOR EACH ROW EXECUTE FUNCTION privacy_capture_delete();
CREATE TRIGGER privacy_preview_delete BEFORE DELETE OR UPDATE OF state ON real_reading_previews
FOR EACH ROW EXECUTE FUNCTION privacy_capture_delete();
CREATE TRIGGER privacy_synthetic_preview_delete BEFORE DELETE OR UPDATE OF state ON reading_privacy_previews
FOR EACH ROW EXECUTE FUNCTION privacy_capture_delete();

CREATE TABLE privacy_restore_guard (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    token uuid NOT NULL,
    backup_hash text NOT NULL,
    source_database text NOT NULL,
    storage_hash text NOT NULL,
    state text NOT NULL CHECK (state IN ('isolated','reconciled'))
);
