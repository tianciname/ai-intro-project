"""Evidence and interpretation data contracts."""
from typing import Literal
from pydantic import Field, model_validator
from ..schema_types import Input, Locator, Side, Text, Topic

class FactInterpretation(Input):
    id: str = Field(pattern=r"^F[a-zA-Z0-9_-]{1,40}$")
    evidence_id: str = Field(pattern=r"^E[0-9]{2,4}$")
    quote: str = Field(min_length=1, max_length=1500)
    interpretation: str = Field(min_length=1, max_length=1500)
    locator_index: int | None = Field(default=None, ge=0, le=19)
    source_hash: str = Field(min_length=64, max_length=64)
    state: Literal["pending", "confirmed", "rejected"] = "pending"
    revision: int = Field(default=0, ge=0)
    reviewed_by: str = Field(default="", max_length=100)
    reviewed_at: str = Field(default="", max_length=50)
    review_log: list[dict[str, str]] = Field(default_factory=list, max_length=50)



class Evidence(Input):
    id: str = Field(pattern=r"^E[0-9]{2,4}$")
    name: str = Field(min_length=1, max_length=80)
    side: Side
    text: Text
    topics: list[Topic] = Field(max_length=5)
    direction: Literal["support", "against"] = "support"
    status: Literal["pending", "checked", "disputed"] = "pending"
    source: str = Field(default="", max_length=180)
    source_group: str = Field(default="", max_length=60)
    origin_id: str = Field(default="", max_length=100)
    submission_state: Literal["private", "submitted"] = "submitted"
    text_review: Literal["pending", "confirmed"] = "confirmed"
    category: Literal["material", "witness", "expert"] = "material"
    locators: list[Locator] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def distinct(self):
        if len(self.topics) != len(set(self.topics)):
            raise ValueError("同一证据不应重复关联一个争点")
        return self



class FactDraft(Input):
    evidence_id: str = Field(pattern=r"^E[0-9]{2,4}$")
    quote: str = Field(min_length=1, max_length=1500)
    interpretation: str = Field(min_length=1, max_length=1500)
    locator_index: int | None = Field(default=None, ge=0, le=19)



class FactDecision(Input):
    expected_revision: int = Field(ge=0)
    state: str = Field(pattern=r"^(confirmed|rejected|pending)$")
    interpretation: str = Field(min_length=1, max_length=1500)

