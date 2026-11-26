from datetime import date

from fastapi import HTTPException
from sqlalchemy import select

from .audit import record
from .catalog import require_series
from .catalog_models import Measure
from .run_models import CheckMark, WatchRun

_RUN_COLUMNS = {"series_id", "ref", "day", "shift", "camera_review", "panel_id"}
_EMBED_KEYS = {"conclusion", "predictions", "compact", "full",
               "compact_prediction", "full_prediction", "compact_predicted",
               "full_predicted"}


def normalize_run(row):
    return {"id": row.id, "series_id": row.series_id, "ref": row.ref, "day": row.day.isoformat(),
            "shift": row.shift, "camera_review": row.camera_review, "recorder": row.recorder,
            "panel_id": getattr(row, "panel_id", None),
            "marks": [{"measure_id": mark.measure_id, "value": mark.value} for mark in row.marks]}


def record_run(db, body, actor):
    require_series(db, body.series_id)
    book = {row.id: row for row in db.scalars(select(Measure))}
    submitted = {mark.measure_id for mark in body.marks}
    if submitted - book.keys():
        raise HTTPException(422, "存在未登记的巡测项目。")
    protected = [row.label for key, row in book.items() if row.locked and key not in submitted]
    if protected:
        raise HTTPException(409, f"记录缺少锁定项目：{'、'.join(protected)}。")
    payload = body.model_dump(exclude={"marks"})
    columns = {key: value for key, value in payload.items() if key in _RUN_COLUMNS}
    row = WatchRun(**columns, recorder=actor,
                   marks=[CheckMark(**mark.model_dump()) for mark in body.marks])
    db.add(row)
    record(db, actor, "record_shadow_run", body.ref)
    db.commit()
    db.refresh(row)
    return row


def attach_embedded(db, body, row, actor):
    """处理与读数同一请求送来的两版预测/显式结论。

    裸 camera_review 只作为旧台账标签，不视为复看员结论，避免把
    “登记时带了个默认 false”误判成已交结论。只有显式 conclusion 才算。
    同一请求内先存预测、后裁结论，因此两版齐全时这一趟正常计分。
    """
    data = body.model_dump(exclude={"marks"})
    if body.model_extra:
        data.update(body.model_extra)
    data["run_id"] = row.id
    data.setdefault("panel_id", row.panel_id)

    from .review_routes import _create_conclusion, _prediction_items
    if _prediction_items(data):
        _create_predictions_safe(db, actor, data, row.id)
    if "conclusion" in data and data.get("conclusion") is not None:
        _create_conclusion(db, actor, data, row.id)
    return row


def _create_predictions_safe(db, actor, data, run_id):
    from .review_routes import _create_predictions
    return _create_predictions(db, actor, data, run_id)
