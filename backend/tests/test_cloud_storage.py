import pytest

from app import cloud_storage
from app.config import Settings
from app.db import Database
from app.local_errors import OperationError
from app.passwords import hash_password


def cloud_settings(base, settings):
    return Settings(**(settings.model_dump() | {
        "access_mode": "cloud", "app_origin": "https://reader.example",
        "cloud_password_hash": hash_password("synthetic cloud password"),
        "cloud_storage_root": base, "book_storage_dir": base / "books",
        "privacy_journal_dir": base / "privacy-journal",
    }))


def test_cloud_storage_requires_explicit_separate_paths(tmp_path, test_settings):
    settings = cloud_settings(tmp_path, test_settings)
    assert cloud_storage.paths(settings) == (tmp_path, tmp_path / "books", tmp_path / "privacy-journal")
    for changed in ({"cloud_storage_root": None}, {"book_storage_dir": tmp_path / "other"},
                    {"privacy_journal_dir": tmp_path / "books" / "journal"}):
        with pytest.raises((OperationError, ValueError)):
            cloud_storage.paths(settings.model_copy(update=changed))


def test_initialize_and_missing_journal_fail_closed(tmp_path, db):
    settings = cloud_settings(tmp_path, db.settings)
    cloud_db = Database(settings)
    with pytest.raises(OperationError):
        cloud_storage.check(settings, cloud_db)
    assert cloud_storage.initialize_new(settings, cloud_db)["journal"] == "ready"
    with pytest.raises(OperationError):
        cloud_storage.initialize_new(settings, cloud_db)
    journal_file = tmp_path / "privacy-journal" / "deletions.sqlite3"
    journal_file.unlink()
    with pytest.raises(OperationError):
        cloud_storage.check(settings, cloud_db)
    assert not journal_file.exists()


def test_initialize_refuses_existing_material(tmp_path, db):
    settings = cloud_settings(tmp_path, db.settings)
    with db.connect() as conn:
        conn.execute("""INSERT INTO ai_usage (id,pilot_id,operation,model,policy_version,price_version,
            payload_hash,status,reserved_usd,accounted_usd)
            VALUES (gen_random_uuid(),'fixture','technical','fixture','fixture','fixture',%s,'cancelled',0,0)""",
                     ("a" * 64,))
    with pytest.raises(OperationError):
        cloud_storage.initialize_new(settings, Database(settings))
    assert not (tmp_path / "privacy-journal").exists()
