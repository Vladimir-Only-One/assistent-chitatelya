from pathlib import Path
from uuid import UUID

from .errors import Problem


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
        except OSError:
            if created:
                try:
                    self.path(key).unlink(missing_ok=True)
                except OSError:
                    pass
            raise Problem("book_storage") from None

    def read(self, key: UUID) -> bytes:
        try:
            return self.path(key).read_bytes()
        except OSError:
            raise Problem("book_storage") from None

    def delete(self, key: UUID):
        try:
            self.path(key).unlink(missing_ok=True)
        except OSError:
            raise Problem("book_storage") from None
