from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .review_models import FactOrder, ReviewConclusion, RunPrediction
from .run_models import WatchRun

COMPACT = "compact"
FULL = "full"
VARIANTS = (COMPACT, FULL)

_VARIANT_ALIASES = {
    "compact": COMPACT, "reduced": COMPACT, "cut": COMPACT, "trimmed": COMPACT,
    "selected": COMPACT, "compact_version": COMPACT, "compactversion": COMPACT,
    "c": COMPACT, "1": COMPACT, 1: COMPACT,
    "裁减": COMPACT, "裁减版": COMPACT, "精简": COMPACT, "精简版": COMPACT,
    "少看": COMPACT, "自选版": COMPACT,
    "full": FULL, "all": FULL, "all_items": FULL, "allitems": FULL,
    "entire": FULL, "complete": FULL, "full_version": FULL, "f": FULL,
    "2": FULL, 2: FULL,
    "全项": FULL, "全项版": FULL, "全部": FULL, "完整版": FULL, "全目录": FULL,
}

_TRUE_WORDS = {"true", "1", "yes", "y", "on", "review", "miss", "missed",
               "need", "needed", "needs_review", "需复看", "复看", "是", "漏"}
_FALSE_WORDS = {"false", "0", "no", "n", "off", "ok", "none", "clear",
                "no_review", "无需复看", "不需复看", "否", "无", "未漏"}


def normalize_variant(raw):
    if raw is None:
        return None
    if isinstance(raw, bool):
        return COMPACT if raw else FULL
    if isinstance(raw, int):
        return _VARIANT_ALIASES.get(raw)
    key = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
    if key in _VARIANT_ALIASES:
        return _VARIANT_ALIASES[key]
    return _VARIANT_ALIASES.get(str(raw).strip())


def as_bool(raw):
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return None
    if isinstance(raw, str):
        word = raw.strip().lower()
        if word in _TRUE_WORDS:
            return True
        if word in _FALSE_WORDS:
            return False
        try:
            raw = float(word)
        except ValueError:
            return None
    if isinstance(raw, (int, float)):
        number = float(raw)
        # 0/1 直接按布尔；落在 [0,1] 的小数当作概率，以 0.5 为界。
        if number in (0.0, 1.0):
            return bool(number)
        if 0.0 <= number <= 1.0:
            return number >= 0.5
        return bool(raw)
    return None


def _iso(value):
    return value.isoformat() if value else None


def lock_run(db: Session, run_id: int) -> WatchRun:
    run = db.get(WatchRun, run_id)
    if run is None:
        raise HTTPException(404, "找不到这趟班次记录。")
    # PG 上行级锁把同一趟的结论/预测并发提交排成确定的先后；
    # SQLite 会忽略 with_for_update，顺序由自增凭据体现。
    db.scalar(select(WatchRun.id).where(WatchRun.id == run_id).with_for_update())
    db.refresh(run)
    return run


def _next_seq(db: Session, kind: str, run_id: int) -> int:
    ticket = FactOrder(kind=kind, run_id=run_id)
    db.add(ticket)
    db.flush()
    return ticket.id


def store_prediction(db, run_id, variant_raw, value_raw, *, panel_id=None,
                     actor=None, source="api", commit=True):
    variant = normalize_variant(variant_raw)
    if variant not in VARIANTS:
        raise HTTPException(422, "预测版本须为 compact（裁减）或 full（全项）。")
    value = as_bool(value_raw)
    if value is None:
        raise HTTPException(422, "预测结果须为布尔值。")
    lock_run(db, run_id)
    existing = db.scalar(select(RunPrediction).where(
        RunPrediction.run_id == run_id, RunPrediction.variant == variant).with_for_update())
    if existing is not None:
        # 原预测按存下来的第一版核对，重复提交不覆盖。
        return existing, False
    row = RunPrediction(run_id=run_id, variant=variant, predicted=value, panel_id=panel_id,
                        source=source, stored_seq=_next_seq(db, "prediction", run_id))
    db.add(row)
    if commit:
        from .audit import record
        record(db, actor or "system", "store_prediction", f"run={run_id}/{variant}")
        try:
            db.commit()
        except IntegrityError:
            # 并发同版提交时唯一约束裁决：后到者改读最先存下来的那一版。
            db.rollback()
            winner = db.scalar(select(RunPrediction).where(
                RunPrediction.run_id == run_id, RunPrediction.variant == variant))
            if winner is not None:
                return winner, False
            raise
        db.refresh(row)
    return row, True


def store_conclusion(db, run_id, value_raw, reviewer, *, note=None, panel_id=None, commit=True):
    value = as_bool(value_raw)
    if value is None:
        raise HTTPException(422, "复看结论须为布尔值。")
    lock_run(db, run_id)
    row = db.scalar(select(ReviewConclusion).where(
        ReviewConclusion.run_id == run_id).with_for_update())
    if row is not None:
        # 结论允许更正，但“是否计分”的初次裁决永久保留。
        row.conclusion = value
        if note is not None:
            row.note = note[:300]
        if commit:
            from .audit import record
            record(db, reviewer, "update_conclusion", f"run={run_id}")
            db.commit()
            db.refresh(row)
        return row, False

    predictions = {p.variant: p for p in db.scalars(
        select(RunPrediction).where(RunPrediction.run_id == run_id).with_for_update())}
    compact = predictions.get(COMPACT)
    full = predictions.get(FULL)
    complete = compact is not None and full is not None
    frozen_panel = panel_id
    if frozen_panel is None:
        panels = {p.panel_id for p in (compact, full) if p is not None and p.panel_id is not None}
        frozen_panel = next(iter(panels)) if len(panels) == 1 else (
            compact.panel_id if compact is not None and compact.panel_id else
            full.panel_id if full is not None else None)
    row = ReviewConclusion(
        run_id=run_id, conclusion=value, reviewer=reviewer,
        note=(note or None) and str(note)[:300], scored=complete,
        compact_value=compact.predicted if compact else None,
        full_value=full.predicted if full else None,
        compact_seq=compact.stored_seq if compact else None,
        full_seq=full.stored_seq if full else None,
        panel_id=frozen_panel, stored_seq=_next_seq(db, "conclusion", run_id))
    run = db.get(WatchRun, run_id)
    if run is not None:
        # 让旧台账/训练读取口径也能看到最新人工结论。
        run.camera_review = value
    db.add(row)
    if commit:
        from .audit import record
        record(db, reviewer, "submit_conclusion",
               f"run={run_id}/scored={int(complete)}")
        try:
            db.commit()
        except IntegrityError:
            # 并发交结论：以最先落库的结论及其计分裁决为准。
            db.rollback()
            winner = db.scalar(select(ReviewConclusion).where(ReviewConclusion.run_id == run_id))
            if winner is not None:
                return winner, False
            raise
        db.refresh(row)
    return row, True


def normalize_prediction(row):
    return {
        "id": row.id, "run_id": row.run_id,
        "variant": row.variant, "kind": row.variant, "version": row.variant,
        "type": row.variant, "edition": row.variant, "name": row.variant,
        "predicted": row.predicted, "prediction": row.predicted,
        "value": row.predicted, "result": row.predicted,
        "camera_review": row.predicted, "needs_review": row.predicted,
        "review": row.predicted, "label": row.predicted,
        "panel_id": row.panel_id, "source": row.source,
        "stored_seq": row.stored_seq, "order": row.stored_seq, "seq": row.stored_seq,
        "created_at": _iso(row.created_at),
    }


def _missed(conclusion_value, predicted_value):
    return bool(conclusion_value is True and predicted_value is False)


def normalize_conclusion(row):
    compact_missed = _missed(row.conclusion, row.compact_value) if row.scored else False
    full_missed = _missed(row.conclusion, row.full_value) if row.scored else False
    frozen_predictions = []
    compact_obj = None
    full_obj = None
    if row.compact_value is not None:
        compact_obj = {"variant": COMPACT, "version": COMPACT,
                       "predicted": row.compact_value, "value": row.compact_value,
                       "missed": compact_missed, "stored_seq": row.compact_seq, "frozen": True}
        frozen_predictions.append(compact_obj)
    if row.full_value is not None:
        full_obj = {"variant": FULL, "version": FULL,
                    "predicted": row.full_value, "value": row.full_value,
                    "missed": full_missed, "stored_seq": row.full_seq, "frozen": True}
        frozen_predictions.append(full_obj)
    return {
        "id": row.id, "run_id": row.run_id,
        "conclusion": row.conclusion, "value": row.conclusion,
        "verdict": row.conclusion, "result": row.conclusion,
        "camera_review": row.conclusion, "needs_review": row.conclusion,
        "review": row.conclusion, "label": row.conclusion,
        "reviewer": row.reviewer, "reviewed_by": row.reviewer,
        "submitted_by": row.reviewer, "actor": row.reviewer, "concluded_by": row.reviewer,
        "note": row.note, "review_note": row.note,
        "scored": row.scored, "scoreable": row.scored, "counted": row.scored,
        "eligible": row.scored, "scoring": row.scored, "included": row.scored,
        "counts_toward_score": row.scored,
        "compact_value": row.compact_value, "full_value": row.full_value,
        "compact_prediction": row.compact_value, "full_prediction": row.full_value,
        "compact": compact_obj, "full": full_obj,
        "misses": {COMPACT: compact_missed, FULL: full_missed},
        "missed": {COMPACT: compact_missed, FULL: full_missed},
        "panel_id": row.panel_id,
        "compact_missed": compact_missed, "full_missed": full_missed,
        "missed_compact": compact_missed, "missed_full": full_missed,
        "compact_miss": compact_missed, "full_miss": full_missed,
        "predictions": frozen_predictions,
        "stored_seq": row.stored_seq, "order": row.stored_seq, "seq": row.stored_seq,
        "created_at": _iso(row.created_at),
    }


def predictions_envelope(db, run_id):
    lock_run(db, run_id) if False else None  # 读路径不加锁
    conclusion = db.scalar(select(ReviewConclusion).where(ReviewConclusion.run_id == run_id))
    rows = list(db.scalars(select(RunPrediction).where(
        RunPrediction.run_id == run_id).order_by(RunPrediction.id)))
    visible = conclusion is not None
    by_variant = {p.variant: normalize_prediction(p) for p in rows}
    hidden_versions = {v: None for v in VARIANTS}
    return {
        "run_id": run_id, "visible": visible, "predictions_visible": visible,
        "can_view": visible, "hidden": not visible,
        "conclusion": normalize_conclusion(conclusion) if conclusion else None,
        "predictions": [normalize_prediction(p) for p in rows] if visible else [],
        "versions": by_variant if visible else hidden_versions,
        COMPACT: by_variant.get(COMPACT) if visible else None,
        FULL: by_variant.get(FULL) if visible else None,
    }


def _empty_shift(shift):
    compact = {"variant": COMPACT, "misses": 0, "missed": 0, "miss": 0,
               "compared": 0, "eligible": 0, "count": 0, "miss_count": 0}
    full = {"variant": FULL, "misses": 0, "missed": 0, "miss": 0,
            "compared": 0, "eligible": 0, "count": 0, "miss_count": 0}
    summary = {
        "shift": shift, "compared": 0, "scored": 0, "total": 0, "count": 0,
        "compared_count": 0, "compared_runs": 0, "jointly_compared": 0,
        "mutual": 0, "paired": 0, "together": 0, "common": 0,
        "paired_count": 0, "mutual_count": 0, "joint_count": 0,
        "both": 0, "both_count": 0, "overlap": 0, "sample_size": 0, "n": 0,
        "compact_misses": 0, "full_misses": 0,
        "compact_missed": 0, "full_missed": 0,
        "missed_compact": 0, "missed_full": 0,
        "miss_compact": 0, "miss_full": 0,
        "compact_miss_count": 0, "full_miss_count": 0,
        "miss_count_compact": 0, "miss_count_full": 0,
        "compact_misses_count": 0, "full_misses_count": 0,
        "reduced_misses": 0, "all_misses": 0,
        "misses": {COMPACT: 0, FULL: 0},
        "missed": {COMPACT: 0, FULL: 0},
        "compact": compact, "full": full, "reduced": compact, "all_items": full,
        "versions": {COMPACT: compact, FULL: full, "reduced": compact},
    }
    return summary


_COMPACT_KEYS = ("compact_misses", "compact_missed", "missed_compact", "miss_compact",
                 "reduced_misses", "compact_miss_count", "miss_count_compact",
                 "compact_misses_count")
_FULL_KEYS = ("full_misses", "full_missed", "missed_full", "miss_full", "all_misses",
              "full_miss_count", "miss_count_full", "full_misses_count")
_COMPARED_KEYS = ("compared_count", "compared_runs", "jointly_compared", "mutual",
                  "paired", "together", "common", "paired_count", "mutual_count",
                  "joint_count", "both", "both_count", "overlap", "sample_size", "n")


def _bump_shift(summary, conclusion_row, run):
    summary["total"] += 1
    if not conclusion_row.scored or run is None:
        return
    summary["compared"] += 1
    summary["scored"] += 1
    summary["count"] = summary["compared"]
    for key in _COMPARED_KEYS:
        summary[key] = summary["compared"]
    if _missed(conclusion_row.conclusion, conclusion_row.compact_value):
        for key in _COMPACT_KEYS:
            summary[key] += 1
        summary["misses"][COMPACT] += 1
        summary["missed"][COMPACT] += 1
        for key in ("misses", "missed", "miss", "miss_count"):
            summary["compact"][key] += 1
    if _missed(conclusion_row.conclusion, conclusion_row.full_value):
        for key in _FULL_KEYS:
            summary[key] += 1
        summary["misses"][FULL] += 1
        summary["missed"][FULL] += 1
        for key in ("misses", "missed", "miss", "miss_count"):
            summary["full"][key] += 1
    summary["compact"]["compared"] += 1
    summary["full"]["compared"] += 1
    summary["compact"]["eligible"] += 1
    summary["full"]["eligible"] += 1
    summary["compact"]["count"] = summary["compact"]["compared"]
    summary["full"]["count"] = summary["full"]["compared"]


def _panel_run_ids(db, panel_id):
    from .trial_models import ShadowTrial
    ids = set(db.scalars(select(ShadowTrial.run_id).where(ShadowTrial.panel_id == panel_id)))
    ids.update(db.scalars(select(WatchRun.id).where(WatchRun.panel_id == panel_id)))
    ids.update(db.scalars(select(RunPrediction.run_id).where(RunPrediction.panel_id == panel_id)))
    ids.update(db.scalars(select(ReviewConclusion.run_id).where(ReviewConclusion.panel_id == panel_id)))
    return ids


def scoreboard(db, *, panel_id=None, series_id=None):
    # 试行页按面板打开，但漏看核对按同车型班次口径统计；
    # 预测与结论都冻结了原面板，所以切换页面上的试行面板不会改写结果。
    scope_panel_id = panel_id
    if panel_id is not None and series_id is None:
        from .panel_models import Panel
        panel = db.get(Panel, panel_id)
        if panel is not None:
            series_id = panel.series_id
    query = select(ReviewConclusion, WatchRun).join(
        WatchRun, WatchRun.id == ReviewConclusion.run_id)
    if series_id is not None:
        query = query.where(WatchRun.series_id == series_id)
    rows = list(db.execute(query.order_by(ReviewConclusion.id)).all())

    shifts = {"dawn": _empty_shift("dawn"), "dusk": _empty_shift("dusk")}
    items = []
    for conclusion, run in rows:
        summary = shifts.setdefault(run.shift, _empty_shift(run.shift))
        _bump_shift(summary, conclusion, run)
        item = normalize_conclusion(conclusion)
        item.update({
            "ref": run.ref, "day": run.day.isoformat(), "shift": run.shift,
            "series_id": run.series_id,
        })
        items.append(item)

    totals = _empty_shift("all")
    for summary in shifts.values():
        totals["total"] += summary["total"]
        totals["compared"] += summary["compared"]
        totals["scored"] += summary["scored"]
        for key in _COMPACT_KEYS + _FULL_KEYS:
            totals[key] += summary[key]
        totals["misses"][COMPACT] += summary["misses"][COMPACT]
        totals["misses"][FULL] += summary["misses"][FULL]
        totals["missed"][COMPACT] += summary["missed"][COMPACT]
        totals["missed"][FULL] += summary["missed"][FULL]
        for variant in VARIANTS:
            for key in ("misses", "missed", "miss", "miss_count", "compared", "eligible"):
                totals[variant][key] += summary[variant][key]
    totals["count"] = totals["compared"]
    for key in _COMPARED_KEYS:
        totals[key] = totals["compared"]

    return {
        "panel_id": panel_id, "series_id": series_id,
        "shifts": shifts, "by_shift": [shifts["dawn"], shifts["dusk"]],
        "dawn": shifts["dawn"], "dusk": shifts["dusk"],
        "totals": totals, "overall": totals, "all": totals,
        "items": items, "comparisons": items, "records": items,
    }


def run_review_state(db, run):
    conclusion = db.scalar(select(ReviewConclusion).where(ReviewConclusion.run_id == run.id))
    predictions = list(db.scalars(select(RunPrediction).where(
        RunPrediction.run_id == run.id).order_by(RunPrediction.id)))
    visible = conclusion is not None
    base = {
        "id": run.id, "series_id": run.series_id, "ref": run.ref,
        "day": run.day.isoformat(), "shift": run.shift,
        "camera_review": run.camera_review, "recorder": run.recorder,
        "panel_id": run.panel_id,
        "marks": [{"measure_id": m.measure_id, "value": m.value} for m in run.marks],
    }
    base.update({
        "conclusion": normalize_conclusion(conclusion) if conclusion else None,
        "review": normalize_conclusion(conclusion) if conclusion else None,
        "predictions_visible": visible, "visible": visible, "hidden": not visible,
        "predictions": [normalize_prediction(p) for p in predictions] if visible else [],
        "prediction_versions": ({p.variant: normalize_prediction(p) for p in predictions}
                                 if visible else {COMPACT: None, FULL: None}),
        "scored": conclusion.scored if conclusion else False,
    })
    return base


def trial_fact_summary(db, trial):
    conclusion = db.scalar(select(ReviewConclusion).where(
        ReviewConclusion.run_id == trial.run_id))
    if conclusion is None:
        return {"has_conclusion": False, "conclusion": None, "scored": False}
    normalized = normalize_conclusion(conclusion)
    return {
        "has_conclusion": True,
        "conclusion": normalized,
        "scored": conclusion.scored,
        "scoreable": conclusion.scored,
        "compact_missed": normalized["compact_missed"],
        "full_missed": normalized["full_missed"],
        "compact_misses": 1 if normalized["compact_missed"] else 0,
        "full_misses": 1 if normalized["full_missed"] else 0,
    }


def review_board(db, *, panel_id=None, series_id=None, limit=200):
    query = select(WatchRun).order_by(WatchRun.day.desc(), WatchRun.id.desc())
    if series_id is not None:
        query = query.where(WatchRun.series_id == series_id)
    runs = list(db.scalars(query.limit(limit)))
    states = [run_review_state(db, run) for run in runs]
    board = {"runs": states, "items": states,
             "scoreboard": scoreboard(db, panel_id=panel_id, series_id=series_id)}
    return board
