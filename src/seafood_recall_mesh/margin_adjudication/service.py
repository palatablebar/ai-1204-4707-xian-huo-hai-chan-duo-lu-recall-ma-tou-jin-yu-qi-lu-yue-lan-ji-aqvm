"""M8 余量裁决服务门面：把三余量画像、确定性排位裁决与冷链折损预测暴露为统一入口。"""

from __future__ import annotations

from typing import Any, Sequence

from seafood_recall_mesh.margin_adjudication.adjudicator import (
    MARGIN_ADJUDICATOR_VERSION,
    MarginAdjudicator,
    build_margin_dimensions,
    risk_level_for_score,
    smooth_margin_component,
)
from seafood_recall_mesh.margin_adjudication.contracts import (
    ColdChainLossProjection,
    MarginAdjudicationInput,
    MarginAdjudicationReport,
    MarginDimensions,
    MarginProfile,
)


class MarginAdjudicationService:
    """余量裁决与冷链折损预测服务（纯计算，不直接持有 SQLite 状态）。"""

    def __init__(self, policy_config: dict[str, Any] | None = None) -> None:
        cfg: dict[str, Any] = {}
        if isinstance(policy_config, dict):
            cfg = policy_config.get("margin_adjudication", {}) or {}
        self._engine = MarginAdjudicator(cfg)

    @property
    def engine(self) -> MarginAdjudicator:
        return self._engine

    @property
    def version(self) -> str:
        return MARGIN_ADJUDICATOR_VERSION

    def dimensions_from_verdict(self, verdict: Any) -> MarginDimensions:
        """从 M5 ``LotFulfillmentVerdict``（含新增余量字段）构造三余量画像输入。"""
        return build_margin_dimensions(
            tolerance_margin_hours=getattr(verdict, "tolerance_margin_hours", 0.0),
            oxygen_margin_mg_l=getattr(verdict, "oxygen_margin_mg_l", 0.0),
            radius_margin_km=getattr(verdict, "radius_margin_km", 0.0),
            estimated_transit_hours=getattr(verdict, "estimated_transit_hours", 0.0),
            endurance_hours=getattr(verdict, "endurance_hours", 0.0),
            oxygen_mg_l=getattr(verdict, "oxygen_mg_l", 0.0),
            min_oxygen_mg_l=getattr(verdict, "min_oxygen_mg_l", 0.0),
            distance_km=getattr(verdict, "distance_km", 0.0),
            effective_radius_km=getattr(verdict, "effective_radius_km", 0.0),
        )

    def build_profile(
        self,
        lot_id: str,
        base_score: float,
        dimensions: MarginDimensions,
    ) -> MarginProfile:
        return self._engine.build_profile(lot_id, base_score, dimensions)

    def adjudicate(
        self,
        items: Sequence[MarginAdjudicationInput | tuple[str, float, MarginDimensions]],
    ) -> MarginAdjudicationReport:
        """对候选批次按三余量裁决排位，返回有序画像报告。"""
        return self._engine.adjudicate(items)

    def project_cold_chain_loss(
        self,
        *,
        lot_id: str,
        planned_kg: float,
        available_kg: float,
        pit_transit_loss_rate: float,
        profile: MarginProfile,
    ) -> ColdChainLossProjection:
        """生成单批次冷链折损预测记录。"""
        return self._engine.project_cold_chain_loss(
            lot_id=lot_id,
            planned_kg=planned_kg,
            available_kg=available_kg,
            pit_transit_loss_rate=pit_transit_loss_rate,
            profile=profile,
        )

    def smooth_component(self, margin: float, reference: float) -> float:
        return smooth_margin_component(margin, reference)

    def risk_level(self, margin_score: float) -> str:
        return risk_level_for_score(margin_score)


__all__ = [
    "ColdChainLossProjection",
    "MARGIN_ADJUDICATOR_VERSION",
    "MarginAdjudicationInput",
    "MarginAdjudicationReport",
    "MarginAdjudicationService",
    "MarginAdjudicator",
    "MarginDimensions",
    "MarginProfile",
    "build_margin_dimensions",
    "risk_level_for_score",
    "smooth_margin_component",
]
