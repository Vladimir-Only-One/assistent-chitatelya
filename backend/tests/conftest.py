import os
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from fastapi.testclient import TestClient
import pytest
import openai

from app.config import Settings
from app.db import Database, migrate
from app.llm import Completion
from app.main import create_app

ORIGIN = "http://127.0.0.1:8080"


@pytest.fixture(autouse=True)
def forbid_real_openai(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("Tests must not create a real OpenAI client")
    monkeypatch.setattr(openai, "OpenAI", blocked)


class StubLLM:
    def __init__(self):
        self.calls = []
        self.result = Completion("Вымышленный ответ", "model-fixture", 12, 4, 16)
        self.error = None

    def answer(self, turns):
        self.calls.append(turns)
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def test_settings(tmp_path):
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set TEST_DATABASE_URL to a separate database whose name ends with _test")
    params = conninfo_to_dict(dsn)
    if not params.get("dbname", "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must name a separate database ending with _test", pytrace=False)
    namespace = f"test_{uuid4().hex}"
    with psycopg.connect(dsn) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(namespace)))
    try:
        settings = Settings(
            database_url=make_conninfo(dsn, options=f"-c search_path={namespace}"),
            app_origin=ORIGIN, openai_api_key="", openai_model="",
            demo_step_seconds=0, worker_poll_seconds=0.1, worker_stale_seconds=2,
            book_storage_dir=tmp_path / "books",
        )
        yield settings
    finally:
        with psycopg.connect(dsn) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(namespace)))


@pytest.fixture
def db(test_settings):
    database = Database(test_settings)
    migrate(database)
    return database


@pytest.fixture
def stub():
    return StubLLM()


@pytest.fixture
def client(db, stub):
    with TestClient(create_app(db.settings, stub), base_url=ORIGIN, headers={"Origin": ORIGIN}) as test_client:
        yield test_client
