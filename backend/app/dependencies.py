from uuid import UUID

from fastapi import Depends, Request

from .db import Database
from .errors import Problem


def get_database(request: Request) -> Database:
    return request.app.state.db


def local_profile(db: Database = Depends(get_database)):
    with db.connect() as conn:
        profile = conn.execute(
            "SELECT id, username, created_at FROM users WHERE username = 'local-test'",
        ).fetchone()
    if profile is None:
        raise Problem("profile_unavailable")
    return profile


def owner_id(profile: dict = Depends(local_profile)) -> UUID:
    return profile["id"]
