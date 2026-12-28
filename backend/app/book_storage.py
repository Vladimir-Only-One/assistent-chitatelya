import hashlib
import logging
from pathlib import Path
from uuid import UUID

from .errors import Problem

log = logging.getLogger(__name__)


def storage_error(operation, error):
    reason = ("missing" if isinstance(error, FileNotFoundError) else
              "denied" if isinstance(error, PermissionError) else "io")
    log.warning("book_storage operation=%s reason=%s errno=%s winerror=%s", operation, reason,
                getattr(error, "errno", None), getattr(error, "winerror", None))
    return Problem({"missing": "book_storage_missing", "denied": "book_storage_denied"}.get(reason, "book_storage"))


class BookStorage:
    def __init__(self, directory: Path):
        self.directory = directory.resolve()

    def path(self, key: UUID) -> Path:
        return self.directory / str(UUID(str(key)))

    def write(self, key: UUID, content: bytes):
        created = False
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self.path(key).open("xb") as file:
                created = True
                file.write(content)
        except OSError as error:
            if created:
                try:
                    self.path(key).unlink(missing_ok=True)
                except OSError:
                    pass
            raise storage_error("write", error) from None

    def read(self, key: UUID) -> bytes:
        try:
            return self.path(key).read_bytes()
        except OSError as error:
            raise storage_error("read", error) from None

    def read_verified(self, key: UUID, expected_sha256: str) -> bytes:
        content = self.read(key)
        if hashlib.sha256(content).hexdigest() != expected_sha256:
            log.warning("book_storage operation=read reason=sha256_mismatch")
            raise Problem("book_storage_integrity")
        return content

    def delete(self, key: UUID):
        try:
            self.path(key).unlink(missing_ok=True)
        except OSError as error:
            raise storage_error("delete", error) from None
