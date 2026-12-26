from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from .contracts import RequestBody

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00]*$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$")]
RequiredText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]+$")]
Version = Annotated[int, Field(ge=1)]
NodeKind = Literal["concept", "question"]
EdgeKind = Literal["relates", "supports", "contradicts", "clarifies", "asks"]
Status = Literal["draft", "confirmed"]
SourceType = Literal["book_fragment", "reading_reflection", "conversation_reflection"]


class Source(RequestBody):
    source_type: SourceType
    source_id: UUID


class Node(RequestBody):
    kind: NodeKind
    name: Name
    description: Text = ""


class NodeEdit(Node):
    version: Version


class Edge(RequestBody):
    from_id: UUID
    to_id: UUID
    kind: EdgeKind
    explanation: RequiredText


class EdgeEdit(Edge):
    version: Version


class SourceAdd(Source):
    version: Version


class Confirm(RequestBody):
    version: Version
