from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .constants import Shift


class MarkEntry(BaseModel):
    measure_id: int = Field(gt=0)
    value: float = Field(ge=0, le=10000, allow_inf_nan=False)


class RunEntry(BaseModel):
    # 允许兼容各种随单字段名；未声明字段进入 model_extra，登记时不会丢。
    model_config = ConfigDict(extra="allow")

    series_id: int = Field(gt=0)
    ref: str = Field(min_length=3, max_length=28, pattern=r"^[A-Z0-9-]+$")
    day: date
    shift: Shift
    # 双班试行登记读数时不必填结论，交给复看员之后提交。
    camera_review: bool | None = None
    panel_id: int | None = Field(default=None, gt=0)
    marks: list[MarkEntry] = Field(min_length=1, max_length=60)

    # 以下仅为“读数与两版预测/结论同一请求提交”的兼容入口，均可选。
    conclusion: Any = None
    predictions: Any = None
    compact: Any = None
    full: Any = None
    compact_prediction: bool | None = None
    full_prediction: bool | None = None
    compact_predicted: bool | None = None
    full_predicted: bool | None = None

    @model_validator(mode="after")
    def reject_duplicate_marks(self):
        if len(self.marks) != len({m.measure_id for m in self.marks}):
            raise ValueError("同一班次的项目不能重复。")
        return self
