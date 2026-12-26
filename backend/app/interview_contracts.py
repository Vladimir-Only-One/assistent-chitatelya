from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from .contracts import RequestBody
from .portrait_contracts import Content, ContextText, Kind, Origin, Version

Mode = Literal["interview", "free", "private"]
Scenario = Literal["general", "inquiry", "argument", "debate"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300, pattern=r"^[^\x00]*$")]


class NewSession(RequestBody):
    mode: Mode
    request_key: UUID | None = None
    scenario: Scenario = "general"
    use_portrait: bool | None = None
    goal: ShortText | None = None
    acknowledged: bool

    @model_validator(mode="after")
    def private(self):
        if self.mode == "private" and self.use_portrait:
            raise ValueError("Private mode cannot use a portrait")
        if self.mode == "interview" and self.scenario != "general":
            raise ValueError("Scenarios are available in free conversations")
        if self.scenario != "general" and not self.goal:
            raise ValueError("A specialized scenario needs a topic or goal")
        return self


class ScenarioChange(RequestBody):
    request_key: UUID
    version: Version
    scenario: Scenario
    goal: ShortText | None = None

    @model_validator(mode="after")
    def require_goal(self):
        if self.scenario != "general" and not self.goal:
            raise ValueError("A specialized scenario needs a topic or goal")
        return self


class ConversationReflection(RequestBody):
    request_key: UUID
    kind: Literal["question", "reflection"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200, pattern=r"^[^\x00]*$")]


class TopicDecision(RequestBody):
    version: Version
    decision: Literal["allow", "decline", "skip"]


class CandidateReview(RequestBody):
    version: Version
    decision: Literal["accept", "reject"]
    content: Content | None = None
    kind: Kind | None = None
    origin: Origin | None = None
    conditions: ContextText | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    target_version: Version | None = None
    as_new: bool = False


class Plan(RequestBody):
    topic_ids: Annotated[list[str], Field(max_length=2)]
    label: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    kind: Literal["clarify", "example", "dilemma", "change_conditions", "new_topic"]
    sensitive: bool
    explanation: ShortText


class CompanionAnswer(RequestBody):
    text: Annotated[str, StringConstraints(max_length=1500)]
    question: Annotated[str, StringConstraints(max_length=350)] | None

    @model_validator(mode="after")
    def one_question(self):
        body = self.text.strip()
        question = (self.question or "").strip().replace("？", "?")
        if ("?" in body or "？" in body or (question and (question.count("?") != 1 or not question.endswith("?")))
                or not (body or question)):
            raise ValueError("At most one main question")
        return self


class Proposal(RequestBody):
    kind: Kind
    content: Content
    origin: Origin
    evidence_ids: Annotated[list[UUID], Field(min_length=1, max_length=3)]
    conditions: ContextText | None
    valid_from: date | None
    valid_until: date | None
    clarification: ShortText | None
    target_id: UUID | None
    target_version: Version | None

    @model_validator(mode="after")
    def validate_candidate(self):
        if (self.target_id is None) != (self.target_version is None):
            raise ValueError("A target needs its version")
        if self.valid_from and self.valid_until and self.valid_from > self.valid_until:
            raise ValueError("Invalid period")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("Duplicate evidence")
        return self


class Analysis(RequestBody):
    candidates: Annotated[list[Proposal], Field(max_length=2)]
