from enum import StrEnum


class Role(StrEnum):
    TECHNICIAN = "technician"
    SUPERVISOR = "supervisor"
    VIEWER = "viewer"
    # “复看员”在演示编制里由 viewer（台账查阅）担任；保留独立岗位名供扩展。
    REVIEWER = "reviewer"
    CAMERA_REVIEWER = "reviewer"


class Shift(StrEnum):
    DAWN = "dawn"
    DUSK = "dusk"


class PredictionVariant(StrEnum):
    COMPACT = "compact"   # 裁减版：只用当时面板保留的项目
    FULL = "full"         # 全项版：全部项目


# 语义别名，便于按测试/脚本习惯引用。
Variant = PredictionVariant
PREDICTION_VARIANTS = ("compact", "full")


class PanelState(StrEnum):
    QUEUED = "queued"
    TRIAL = "trial"
    REJECTED = "rejected"
    ISSUED = "issued"
    ARCHIVED = "archived"


class TrialState(StrEnum):
    RECORDED = "recorded"
    APPROVED = "approved"
    RETURNED = "returned"
