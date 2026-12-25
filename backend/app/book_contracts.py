from typing import Annotated

from pydantic import Field, StringConstraints

from .contracts import RequestBody

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\x00]*$")]
OptionalText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300, pattern=r"^[^\x00]*$")]


class BookMetadata(RequestBody):
    title: Name
    author: Name
    edition: OptionalText | None = None
    language: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40, pattern=r"^[^\x00]*$")] | None = None


class BookEdit(BookMetadata):
    version: Annotated[int, Field(strict=True, ge=1)]
