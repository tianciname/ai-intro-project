from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Side = Literal["p", "d"]
Topic = Literal["agreement", "delivery", "term", "repaid", "interest", "basis", "breach", "loss", "excuse", "creation", "publication", "damages", "license"]
Text = Annotated[str, Field(min_length=1, max_length=8000)]


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Locator(Input):
    """材料里的具体位置：PDF 页码、图片页码标签或音频起止毫秒。"""

    asset: str = Field(default="", max_length=60)
    page: int | None = Field(default=None, ge=1, le=2000)
    start_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    end_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    label: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def within_bounds(self):
        if self.end_ms is not None and self.start_ms is None:
            raise ValueError("填写结束时间时需同时填写开始时间")
        if self.start_ms is not None and self.end_ms is not None and self.end_ms <= self.start_ms:
            raise ValueError("结束时间应晚于开始时间")
        if not (self.asset or self.page or self.start_ms is not None or self.label):
            raise ValueError("请至少填写页码、时间码或标签之一")
        return self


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
    category: Literal["material", "witness", "expert"] = "material"
    locators: list[Locator] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def distinct(self):
        if len(self.topics) != len(set(self.topics)):
            raise ValueError("同一证据不应重复关联一个争点")
        return self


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
    use_model: bool = False

    @model_validator(mode="after")
    def valid_evidence(self):
        from .law import topics_for

        allowed = set(topics_for(self.kind))
        if len({e.id for e in self.evidence}) != len(self.evidence):
            raise ValueError("证据编号重复")
        if any(set(e.topics) - allowed for e in self.evidence):
            raise ValueError("证据争点与所选案由不一致")
        if sum(len(e.text) for e in self.evidence) > 80000:
            raise ValueError("材料总长超过 8 万字，请分段整理")
        return self
