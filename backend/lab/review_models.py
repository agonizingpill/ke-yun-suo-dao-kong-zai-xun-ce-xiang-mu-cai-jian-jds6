from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class FactOrder(Base):
    """全局落库顺序凭据。

    结论与预测可能并发提交；同一趟内谁先拿到凭据自增号，谁就是
    “先存下来”的那一方。
    """

    __tablename__ = "fact_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("watch_runs.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class RunPrediction(Base):
    """同一趟录像的一版预测：variant 为 compact（裁减）或 full（全项）。"""

    __tablename__ = "run_predictions"
    __table_args__ = (
        UniqueConstraint("run_id", "variant", name="one_prediction_version_per_run"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("watch_runs.id"), index=True)
    variant: Mapped[str] = mapped_column(String(10), index=True)
    predicted: Mapped[bool] = mapped_column(Boolean)
    # 登记读数时当时选中的试行面板；之后更换面板不影响这里。
    panel_id: Mapped[int | None] = mapped_column(ForeignKey("panels.id"), nullable=True)
    source: Mapped[str | None] = mapped_column(String(20))
    stored_seq: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ReviewConclusion(Base):
    """复看员交回的结论（人工判定这一趟是否该复看）。

    scored 在结论落库的瞬间冻结：只有裁减、全项两版预测都已先存齐，
    这一趟才计分；否则永久不计分，事后补来的预测也不能让它复活。
    compact_value/full_value/panel_id 同时冻结当时核对所用的原预测，
    晚到的结论和之后更换试行面板都照这份快照核对。
    """

    __tablename__ = "review_conclusions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("watch_runs.id"), unique=True, index=True)
    conclusion: Mapped[bool] = mapped_column(Boolean)
    reviewer: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(String(300))
    scored: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    compact_value: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    full_value: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    panel_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    compact_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    full_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stored_seq: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
