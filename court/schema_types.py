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


