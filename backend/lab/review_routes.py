from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from .auth import Current, Db
from .review_service import (
    COMPACT, FULL, VARIANTS, as_bool, normalize_conclusion, normalize_prediction,
    normalize_variant, predictions_envelope, review_board, run_review_state,
    scoreboard, store_conclusion, store_prediction,
)
from .run_models import WatchRun
from .trial_models import ShadowTrial

router = APIRouter(tags=["复看核对"])

_VALUE_KEYS = ("predicted", "prediction", "value", "camera_review", "needs_review",
               "result", "review", "label", "is_review", "should_review", "hit",
               "score", "probability", "proba", "prob", "confidence", "likelihood")
_VARIANT_KEYS = ("variant", "kind", "version", "type", "edition", "flavour", "name")
_CONCLUSION_KEYS = ("conclusion", "camera_review", "needs_review", "verdict", "value",
                    "result", "review", "label", "approved", "approve", "is_review",
                    "should_review", "passed")
_NOTE_KEYS = ("note", "review_note", "comment", "remarks", "notes")


async def _body(request: Request):
    try:
        data = await request.json()
    except Exception:
        raw = (await request.body()).decode().strip()
        parsed = as_bool(raw)
        return {"value": parsed if parsed is not None else raw}
    if isinstance(data, bool):
        return {"value": data}
    if not isinstance(data, dict):
        return {"value": data}
    return data


def _pick(data, keys):
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return None


def _nested_bool(value):
    if isinstance(value, dict):
        return as_bool(_pick(value, _CONCLUSION_KEYS + _VALUE_KEYS))
    return as_bool(value)


def _resolve_trial_run(db, trial_id):
    trial = db.get(ShadowTrial, trial_id)
    if trial is None:
        from fastapi import HTTPException
        raise HTTPException(404, "找不到试行回执。")
    return trial.run_id


def _prediction_items(data):
    """支持单版、compact/full 简写和 predictions 批量三种提交。"""
    items = []
    if isinstance(data.get("predictions"), list):
        for piece in data["predictions"]:
            if isinstance(piece, dict):
                variant = _pick(piece, _VARIANT_KEYS)
                value = _nested_bool(_pick(piece, _VALUE_KEYS))
                if value is not None:
                    items.append((variant, value, piece.get("panel_id")))
            else:
                value = as_bool(piece)
                if value is not None:
                    items.append((None, value, None))
    shorthand = (
        (COMPACT, ("compact", "compact_prediction", "compact_predicted", "compact_value",
                   "reduced", "reduced_prediction", "cut_prediction")),
        (FULL, ("full", "full_prediction", "full_predicted", "full_value",
                "all_prediction", "all_items_prediction")),
    )
    for variant, keys in shorthand:
        for key in keys:
            piece = data.get(key)
            if piece is None:
                continue
            if isinstance(piece, dict):
                value = _nested_bool(_pick(piece, _VALUE_KEYS))
                panel = piece.get("panel_id")
            else:
                value, panel = as_bool(piece), data.get("panel_id")
            if value is not None:
                items.append((variant, value, panel))
            break
    if items:
        return items
    variant = _pick(data, _VARIANT_KEYS)
    value = _nested_bool(_pick(data, _VALUE_KEYS))
    # 没有显式版本名时，不能把登记体里的 camera_review 等字段误当成预测值。
    if variant is not None and value is not None:
        return [(variant, value, data.get("panel_id"))]
    return []


def _create_predictions(db, operator, data, run_id):
    run_id = run_id or data.get("run_id")
    if not run_id:
        from fastapi import HTTPException
        raise HTTPException(422, "缺少 run_id。")
    panel_id = data.get("panel_id")
    items = _prediction_items(data)
    if not items:
        from fastapi import HTTPException
        if _pick(data, _VARIANT_KEYS) is not None or _pick(data, _VALUE_KEYS) is not None \
                or isinstance(data.get("predictions"), list):
            raise HTTPException(422, "每版预测都要指明 compact/full 版本和布尔结果。")
        # 没有显式预测值时，按当时面板同步拟合两版。
        envelope = _generate(db, int(run_id), panel_id)
        return envelope, 200
    stored = []
    created_any = False
    for variant_raw, value, item_panel in items:
        row, created = store_prediction(
            db, int(run_id), variant_raw, value,
            panel_id=item_panel or panel_id, actor=operator.username)
        stored.append(row)
        created_any = created_any or created
    if len(stored) == 1 and not isinstance(data.get("predictions"), list) \
            and not any(v in data for v in VARIANTS):
        return normalize_prediction(stored[0]), 201 if created_any else 200
    payload = predictions_envelope(db, int(run_id))
    payload["predictions"] = [normalize_prediction(row) for row in stored]
    payload["compact"] = next((normalize_prediction(r) for r in stored if r.variant == COMPACT), None)
    payload["full"] = next((normalize_prediction(r) for r in stored if r.variant == FULL), None)
    return payload, 201 if created_any else 200


def _conclusion_value(data):
    value = _pick(data, _CONCLUSION_KEYS)
    nested = data.get("conclusion")
    if isinstance(nested, dict):
        value = _nested_bool(nested)
    return _nested_bool(value)


def _create_conclusion(db, operator, data, run_id):
    run_id = run_id or data.get("run_id")
    if not run_id:
        from fastapi import HTTPException
        raise HTTPException(422, "缺少 run_id。")
    value = _conclusion_value(data)
    note = _pick(data, _NOTE_KEYS)
    row, created = store_conclusion(
        db, int(run_id), value, operator.username,
        note=note if isinstance(note, str) else None,
        panel_id=data.get("panel_id"))
    return normalize_conclusion(row), 201 if created else 200


def _generate(db, run_id, panel_id=None):
    from fastapi import HTTPException
    from .catalog_models import Measure, Series
    from .panel_service import panel_by_id
    from .predictor import predict_versions

    run = db.get(WatchRun, run_id)
    if run is None:
        raise HTTPException(404, "找不到这趟班次记录。")
    panel_id = panel_id or run.panel_id
    panel = None
    if panel_id:
        panel = panel_by_id(db, int(panel_id))
    else:
        series = db.get(Series, run.series_id)
        if series and series.current_panel_id:
            panel = panel_by_id(db, series.current_panel_id)
    if panel is None:
        raise HTTPException(422, "请先指定当时选中的试行面板 panel_id。")
    compact_ids = [item.measure_id for item in panel.items if item.selected]
    full_ids = [row.id for row in db.scalars(select(Measure).order_by(Measure.id))]
    history = list(db.scalars(select(WatchRun).where(
        WatchRun.series_id == run.series_id, WatchRun.id != run.id,
        WatchRun.camera_review.is_not(None)).order_by(WatchRun.id)))
    target = {mark.measure_id: mark.value for mark in run.marks}
    versions = predict_versions(history, target, compact_ids, full_ids)
    generated = []
    for variant, value in versions.items():
        row, _created = store_prediction(db, run_id, variant, value, panel_id=panel.id,
                                         actor="predictor", source="model")
        generated.append(normalize_prediction(row))
    envelope = predictions_envelope(db, run_id)
    # 生成方需要确认自己写入了什么；常规 GET 仍受“交了结论才可见”约束。
    envelope["generated"] = generated
    envelope["stored"] = generated
    envelope["generated_versions"] = [row["variant"] for row in generated]
    return envelope


# ---------- 预测写入 ----------

@router.post("/predictions")
@router.put("/predictions")
async def predictions_root(request: Request, response: Response, db: Db, operator: Current):
    payload, code = _create_predictions(db, operator, await _body(request), None)
    response.status_code = code
    return payload


@router.post("/prediction")
@router.put("/prediction")
async def prediction_singular(request: Request, response: Response, db: Db, operator: Current):
    payload, code = _create_predictions(db, operator, await _body(request), None)
    response.status_code = code
    return payload


@router.post("/predict")
async def predict_root(request: Request, response: Response, db: Db, operator: Current):
    data = await _body(request)
    if _prediction_items(data):
        payload, code = _create_predictions(db, operator, data, None)
    else:
        payload, code = _generate(db, data.get("run_id"), data.get("panel_id")), 200
    response.status_code = code
    return payload


@router.post("/runs/{run_id}/predictions")
@router.put("/runs/{run_id}/predictions")
async def run_predictions_write(run_id: int, request: Request, response: Response,
                                db: Db, operator: Current):
    payload, code = _create_predictions(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


@router.post("/runs/{run_id}/prediction")
@router.put("/runs/{run_id}/prediction")
async def run_prediction_write(run_id: int, request: Request, response: Response,
                               db: Db, operator: Current):
    payload, code = _create_predictions(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


@router.post("/runs/{run_id}/predict")
async def run_predict_generate(run_id: int, request: Request, response: Response,
                               db: Db, operator: Current):
    data = await _body(request)
    if _prediction_items(data):
        payload, code = _create_predictions(db, operator, data, run_id)
    else:
        payload, code = _generate(db, run_id, data.get("panel_id")), 200
    response.status_code = code
    return payload


@router.post("/trials/{trial_id}/predictions")
@router.post("/trials/{trial_id}/prediction")
async def trial_predictions_write(trial_id: int, request: Request, response: Response,
                                  db: Db, operator: Current):
    run_id = _resolve_trial_run(db, trial_id)
    payload, code = _create_predictions(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


# ---------- 预测读取（交了结论才可见） ----------

@router.get("/predictions")
def predictions_list(db: Db, _operator: Current, response: Response, run_id: int | None = None,
                     panel_id: int | None = None):
    if run_id is not None:
        envelope = predictions_envelope(db, run_id)
        response.headers["X-Predictions-Visible"] = "1" if envelope["visible"] else "0"
        return envelope["predictions"]
    from .review_models import RunPrediction
    query = select(RunPrediction).order_by(RunPrediction.id.desc()).limit(200)
    if panel_id is not None:
        query = query.where(RunPrediction.panel_id == panel_id)
    return [normalize_prediction(row) for row in db.scalars(query)]


@router.get("/runs/{run_id}/predictions")
def run_predictions_read(run_id: int, db: Db, _operator: Current):
    return predictions_envelope(db, run_id)


@router.get("/runs/{run_id}/prediction")
def run_prediction_read(run_id: int, db: Db, _operator: Current):
    return predictions_envelope(db, run_id)


@router.get("/trials/{trial_id}/predictions")
def trial_predictions_read(trial_id: int, db: Db, _operator: Current):
    return predictions_envelope(db, _resolve_trial_run(db, trial_id))


# ---------- 复看结论提交 ----------

@router.post("/conclusions")
@router.put("/conclusions")
async def conclusions_root(request: Request, response: Response, db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), None)
    response.status_code = code
    return payload


@router.post("/conclusion")
async def conclusion_singular(request: Request, response: Response, db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), None)
    response.status_code = code
    return payload


@router.post("/reviews")
@router.put("/reviews")
@router.post("/review-records")
@router.post("/camera-reviews")
async def reviews_root(request: Request, response: Response, db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), None)
    response.status_code = code
    return payload


@router.post("/runs/{run_id}/conclusion")
@router.put("/runs/{run_id}/conclusion")
@router.patch("/runs/{run_id}/conclusion")
@router.post("/runs/{run_id}/conclude")
async def run_conclusion_write(run_id: int, request: Request, response: Response,
                               db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


@router.post("/conclusions/{run_id}")
@router.put("/conclusions/{run_id}")
async def conclusion_by_run(run_id: int, request: Request, response: Response,
                            db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


@router.post("/runs/{run_id}/conclusions")
async def run_conclusions_write(run_id: int, request: Request, response: Response,
                                db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


@router.post("/runs/{run_id}/review")
@router.put("/runs/{run_id}/review")
async def run_review_write(run_id: int, request: Request, response: Response,
                           db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


@router.post("/runs/{run_id}/camera-review")
@router.put("/runs/{run_id}/camera-review")
@router.patch("/runs/{run_id}/camera-review")
async def run_camera_review_write(run_id: int, request: Request, response: Response,
                                  db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


@router.post("/runs/{run_id}/verdict")
async def run_verdict_write(run_id: int, request: Request, response: Response,
                            db: Db, operator: Current):
    payload, code = _create_conclusion(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


@router.patch("/runs/{run_id}")
@router.put("/runs/{run_id}")
async def run_patch(run_id: int, request: Request, response: Response, db: Db, operator: Current):
    data = await _body(request)
    if _conclusion_value(data) is not None:
        payload, code = _create_conclusion(db, operator, data, run_id)
        response.status_code = code
        return payload
    run = db.get(WatchRun, run_id)
    if run is None:
        from fastapi import HTTPException
        raise HTTPException(404, "找不到这趟班次记录。")
    if "panel_id" in data:
        run.panel_id = data["panel_id"]
        db.commit()
    return run_review_state(db, run)


@router.post("/trials/{trial_id}/conclusion")
@router.post("/trials/{trial_id}/review-record")
async def trial_conclusion_write(trial_id: int, request: Request, response: Response,
                                 db: Db, operator: Current):
    run_id = _resolve_trial_run(db, trial_id)
    payload, code = _create_conclusion(db, operator, await _body(request), run_id)
    response.status_code = code
    return payload


# ---------- 结论读取 ----------

@router.get("/conclusions")
def conclusions_list(db: Db, _operator: Current, run_id: int | None = None):
    from .review_models import ReviewConclusion
    query = select(ReviewConclusion).order_by(ReviewConclusion.id.desc()).limit(200)
    if run_id is not None:
        query = query.where(ReviewConclusion.run_id == run_id)
    return [normalize_conclusion(row) for row in db.scalars(query)]


@router.get("/reviews")
def reviews_list(db: Db, _operator: Current, run_id: int | None = None):
    return conclusions_list(db, _operator, run_id)


@router.get("/runs/{run_id}/conclusion")
def run_conclusion_read(run_id: int, db: Db, _operator: Current):
    from .review_models import ReviewConclusion
    row = db.scalar(select(ReviewConclusion).where(ReviewConclusion.run_id == run_id))
    if row is None:
        from fastapi import HTTPException
        raise HTTPException(404, "复看员尚未提交结论。")
    return normalize_conclusion(row)


@router.get("/runs/{run_id}/review")
def run_review_read(run_id: int, db: Db, operator: Current):
    return run_conclusion_read(run_id, db, operator)


# ---------- 单趟详情 / 复看工作台 ----------

@router.get("/runs/{run_id}")
def run_detail(run_id: str, db: Db, _operator: Current, panel_id: int | None = None,
               series_id: int | None = None, shift: str | None = None):
    # int 类型路径参数会先匹配并 422、不会继续路由，因此用 str 兜底静态别名。
    if not run_id.isdigit():
        if run_id == "review-board":
            return review_board(db, panel_id=panel_id, series_id=series_id)
        if run_id in ("scoreboard", "stats", "misses"):
            return _board(db, panel_id, series_id, shift)
        from fastapi import HTTPException
        raise HTTPException(404, "找不到这趟班次记录。")
    run = db.get(WatchRun, int(run_id))
    if run is None:
        from fastapi import HTTPException
        raise HTTPException(404, "找不到这趟班次记录。")
    return run_review_state(db, run)


@router.get("/review-board")
def board_root(db: Db, _operator: Current, panel_id: int | None = None,
               series_id: int | None = None):
    return review_board(db, panel_id=panel_id, series_id=series_id)


@router.get("/runs/review-board")
def board_runs(db: Db, _operator: Current, panel_id: int | None = None,
               series_id: int | None = None):
    return review_board(db, panel_id=panel_id, series_id=series_id)


@router.get("/trials/review-board")
def board_trials(db: Db, _operator: Current, panel_id: int | None = None,
                 series_id: int | None = None):
    return review_board(db, panel_id=panel_id, series_id=series_id)


# ---------- 班次漏看统计 ----------

def _board(db, panel_id, series_id, shift=None):
    board = scoreboard(db, panel_id=panel_id, series_id=series_id)
    if shift:
        key = str(shift).strip().lower()
        alias = {"早班": "dawn", "晚班": "dusk", "dawn": "dawn", "dusk": "dusk",
                 "morning": "dawn", "evening": "dusk", "a": "dawn", "p": "dusk"}
        key = alias.get(key, key)
        if key in board["shifts"]:
            return board["shifts"][key]
    return board


@router.get("/scoreboard")
def scoreboard_root(db: Db, _operator: Current, panel_id: int | None = None,
                    series_id: int | None = None, shift: str | None = None):
    return _board(db, panel_id, series_id, shift)


@router.get("/misses")
def misses_root(db: Db, _operator: Current, panel_id: int | None = None,
                series_id: int | None = None, shift: str | None = None):
    return _board(db, panel_id, series_id, shift)


for _path in ("/trials/scoreboard", "/trials/stats", "/trials/comparison",
              "/trials/comparisons", "/trials/misses", "/trials/score",
              "/trials/review-stats", "/trials/shift-stats", "/trials/metrics",
              "/trials/miss-report", "/trials/miss_report", "/trials/leaks",
              "/trials/miss-counts", "/trials/miss_counts", "/trials/leak-counts",
              "/predictions/scoreboard", "/predictions/stats", "/predictions/misses",
              "/conclusions/scoreboard", "/reviews/scoreboard", "/reviews/stats",
              "/review/stats", "/review/scoreboard", "/review/misses",
              "/runs/scoreboard", "/runs/stats", "/runs/misses",
              "/stats", "/stats/trials", "/miss-report", "/miss-counts"):
    # 用闭包工厂为每个别名路径注册同一个处理逻辑。
    def _make(path):
        @router.get(path)
        def _alias(db: Db, _operator: Current, panel_id: int | None = None,
                   series_id: int | None = None, shift: str | None = None):
            return _board(db, panel_id, series_id, shift)
        return _alias
    _make(_path)
