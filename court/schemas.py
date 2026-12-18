"""Case contract; shared and evidence types are re-exported for compatibility."""
from datetime import date
from typing import Literal
from pydantic import Field, model_validator
from .schema_types import Input, Locator, Side, Topic, Text
from .evidence.models import Evidence, FactInterpretation

class Docket(Input):
    title: str = Field(min_length=1, max_length=80)
    kind: Literal["loan", "general", "copyright"] = "loan"
    plaintiff: Text
    defendant: Text
    occurred: date | None = None
    p_context: str = Field(default="", max_length=300)
    d_context: str = Field(default="", max_length=300)
    p_argument: str = Field(default="", max_length=1200)
    d_argument: str = Field(default="", max_length=1200)
    evidence: list[Evidence] = Field(default_factory=list, max_length=40)
    ack_overrides: dict[Literal["agreement", "delivery"], Literal["confirmed", "rejected"]] = Field(default_factory=dict)
    plaintiff_state: Literal["private", "submitted"] = "submitted"
    defendant_state: Literal["private", "submitted"] = "submitted"
    p_argument_state: Literal["private", "submitted"] = "private"
    d_argument_state: Literal["private", "submitted"] = "private"
    interpretations: list[FactInterpretation] = Field(default_factory=list, max_length=100)
    use_model: bool = False

    @model_validator(mode="after")
    def valid_evidence(self):
        from .law import topics_for

        allowed = set(topics_for(self.kind))
        if len({e.id for e in self.evidence}) != len(self.evidence):
            raise ValueError("证据编号重复")
        if any(set(e.topics) - allowed for e in self.evidence):
            raise ValueError("证据争点与所选案由不一致")
        ids = {e.id for e in self.evidence}
        if len({f.id for f in self.interpretations}) != len(self.interpretations):
            raise ValueError("事实解释编号重复")
        if any(f.evidence_id not in ids for f in self.interpretations):
            raise ValueError("事实解释关联的材料不存在")
        if sum(len(e.text) for e in self.evidence) > 80000:
            raise ValueError("材料总长超过 8 万字，请分段整理")
        return self
