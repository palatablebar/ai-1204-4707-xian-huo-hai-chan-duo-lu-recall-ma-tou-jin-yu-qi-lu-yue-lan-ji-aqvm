"""M8 余量裁决契约：耐受时长余量、溶氧余量、配送半径余量画像与冷链折损预测记录。

裁决只消费三类可复算的物理余量：

- ``tolerance_margin_hours``：耐受时长余量 = 货批耐受时长 - 冷链预估运输时长（小时）；
- ``oxygen_margin_mg_l``：溶氧余量 = 码头活水池实时溶氧 - 货批溶氧下限（mg/L）；
- ``radius_margin_km``：配送半径余量 = min(货批最大配送半径, 买家请求半径) - 实际距离（公里）。

硬准入线（M5）只负责把负余量/越线货批挡在门外；M8 让通过门禁的货批在精排阶段
“看见余量”，以有界、确定性、无人工开关的方式完成最终排位裁决。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

RISK_COMFORTABLE = "COMFORTABLE"
RISK_ADEQUATE = "ADEQUATE"
RISK_TIGHT = "TIGHT"
RISK_CRITICAL = "CRITICAL"

RISK_ORDER = (RISK_COMFORTABLE, RISK_ADEQUATE, RISK_TIGHT, RISK_CRITICAL)

LOSS_KIND_PROJECTED = "PROJECTED_TRANSIT_LOSS"


@dataclass(frozen=True)
class MarginDimensions:
    """单个货批相对三条准入红线的物理余量及构成原始量。"""

    tolerance_margin_hours: float
    oxygen_margin_mg_l: float
    radius_margin_km: float
    estimated_transit_hours: float
    endurance_hours: float
    oxygen_mg_l: float
    min_oxygen_mg_l: float
    distance_km: float
    effective_radius_km: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "tolerance_margin_hours": round(float(self.tolerance_margin_hours), 4),
            "oxygen_margin_mg_l": round(float(self.oxygen_margin_mg_l), 4),
            "radius_margin_km": round(float(self.radius_margin_km), 4),
            "estimated_transit_hours": round(float(self.estimated_transit_hours), 4),
            "endurance_hours": round(float(self.endurance_hours), 4),
            "oxygen_mg_l": round(float(self.oxygen_mg_l), 4),
            "min_oxygen_mg_l": round(float(self.min_oxygen_mg_l), 4),
            "distance_km": round(float(self.distance_km), 4),
            "effective_radius_km": round(float(self.effective_radius_km), 4),
        }


@dataclass(frozen=True)
class MarginProfile:
    """单货批的三余量归一化安全分、综合余量分、有界裁决系数与裁决后分数。"""

    lot_id: str
    dimensions: MarginDimensions
    tolerance_component: float
    oxygen_component: float
    radius_component: float
    margin_score: float
    bottleneck_score: float
    safety_factor: float
    risk_level: str
    base_score: float
    adjudication_score: float
    adjudication_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = self.dimensions.to_dict()
        data.update(
            {
                "lot_id": self.lot_id,
                "tolerance_component": round(self.tolerance_component, 6),
                "oxygen_component": round(self.oxygen_component, 6),
                "radius_component": round(self.radius_component, 6),
                "margin_score": round(self.margin_score, 6),
                "bottleneck_score": round(self.bottleneck_score, 6),
                "safety_factor": round(self.safety_factor, 6),
                "risk_level": self.risk_level,
                "base_score": round(self.base_score, 6),
                "merit_score": round(self.base_score, 6),
                "adjudication_score": round(self.adjudication_score, 6),
                "final_score": round(self.adjudication_score, 6),
                "adjudication_reason": self.adjudication_reason,
            }
        )
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> MarginProfile:
        dims = MarginDimensions(
            tolerance_margin_hours=float(raw.get("tolerance_margin_hours", 0.0)),
            oxygen_margin_mg_l=float(raw.get("oxygen_margin_mg_l", 0.0)),
            radius_margin_km=float(raw.get("radius_margin_km", 0.0)),
            estimated_transit_hours=float(raw.get("estimated_transit_hours", 0.0)),
            endurance_hours=float(raw.get("endurance_hours", 0.0)),
            oxygen_mg_l=float(raw.get("oxygen_mg_l", 0.0)),
            min_oxygen_mg_l=float(raw.get("min_oxygen_mg_l", 0.0)),
            distance_km=float(raw.get("distance_km", 0.0)),
            effective_radius_km=float(raw.get("effective_radius_km", 0.0)),
        )
        base_score = float(raw.get("base_score", raw.get("merit_score", 0.0)))
        return cls(
            lot_id=str(raw["lot_id"]),
            dimensions=dims,
            tolerance_component=float(raw.get("tolerance_component", 0.0)),
            oxygen_component=float(raw.get("oxygen_component", 0.0)),
            radius_component=float(raw.get("radius_component", 0.0)),
            margin_score=float(raw.get("margin_score", 0.0)),
            bottleneck_score=float(raw.get("bottleneck_score", 0.0)),
            safety_factor=float(raw.get("safety_factor", 1.0)),
            risk_level=str(raw.get("risk_level", RISK_ADEQUATE)),
            base_score=base_score,
            adjudication_score=float(
                raw.get(
                    "adjudication_score",
                    raw.get("final_score", base_score),
                )
            ),
            adjudication_reason=str(raw.get("adjudication_reason", "")),
        )


@dataclass(frozen=True)
class ColdChainLossProjection:
    """单批次冷链折损预测：以 PIT 历史运输折损率为基底，按薄余量风险放大。

    该对象由重排引擎随榜单写入版本化缓存，再由 M7 审计器封装为带单号的
    ``ColdChainLossRecord`` 持久化进审计单，保证从既有审计入口回读的是同一批结果。
    """

    lot_id: str
    planned_kg: float
    available_kg: float
    pit_transit_loss_rate: float
    margin_risk_multiplier: float
    projected_loss_rate: float
    estimated_loss_kg: float
    margin_score: float
    risk_level: str
    tolerance_margin_hours: float
    oxygen_margin_mg_l: float
    radius_margin_km: float
    record_kind: str = LOSS_KIND_PROJECTED

    def to_dict(self) -> dict[str, Any]:
        return {
            "lot_id": self.lot_id,
            "record_kind": self.record_kind,
            "planned_kg": round(self.planned_kg, 3),
            "dispatched_kg": round(self.planned_kg, 3),
            "available_kg": round(self.available_kg, 3),
            "pit_transit_loss_rate": round(self.pit_transit_loss_rate, 6),
            "historical_loss_rate": round(self.pit_transit_loss_rate, 6),
            "margin_risk_multiplier": round(self.margin_risk_multiplier, 6),
            "projected_loss_rate": round(self.projected_loss_rate, 6),
            "loss_rate": round(self.projected_loss_rate, 6),
            "estimated_loss_kg": round(self.estimated_loss_kg, 3),
            "loss_kg": round(self.estimated_loss_kg, 3),
            "margin_score": round(self.margin_score, 6),
            "risk_level": self.risk_level,
            "tolerance_margin_hours": round(self.tolerance_margin_hours, 4),
            "oxygen_margin_mg_l": round(self.oxygen_margin_mg_l, 4),
            "radius_margin_km": round(self.radius_margin_km, 4),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ColdChainLossProjection:
        return cls(
            lot_id=str(raw["lot_id"]),
            planned_kg=float(raw.get("planned_kg", raw.get("dispatched_kg", 0.0))),
            available_kg=float(raw.get("available_kg", 0.0)),
            pit_transit_loss_rate=float(
                raw.get("pit_transit_loss_rate", raw.get("historical_loss_rate", 0.0))
            ),
            margin_risk_multiplier=float(raw.get("margin_risk_multiplier", 1.0)),
            projected_loss_rate=float(raw.get("projected_loss_rate", raw.get("loss_rate", 0.0))),
            estimated_loss_kg=float(raw.get("estimated_loss_kg", raw.get("loss_kg", 0.0))),
            margin_score=float(raw.get("margin_score", 0.0)),
            risk_level=str(raw.get("risk_level", RISK_ADEQUATE)),
            tolerance_margin_hours=float(raw.get("tolerance_margin_hours", 0.0)),
            oxygen_margin_mg_l=float(raw.get("oxygen_margin_mg_l", 0.0)),
            radius_margin_km=float(raw.get("radius_margin_km", 0.0)),
            record_kind=str(raw.get("record_kind", LOSS_KIND_PROJECTED)),
        )


@dataclass(frozen=True)
class MarginAdjudicationReport:
    """整批通过硬门禁货批的余量裁决报告，``profiles`` 已按裁决分降序排列。"""

    profiles: tuple[MarginProfile, ...]
    weights: dict[str, float]
    reference_scales: dict[str, float]
    score_floor: float
    config_fingerprint: str
    adjudicator_version: str = "margin-adjudication-v1"

    def ordered_lot_ids(self) -> tuple[str, ...]:
        return tuple(p.lot_id for p in self.profiles)

    def profile_by_lot(self) -> dict[str, MarginProfile]:
        return {p.lot_id: p for p in self.profiles}

    def to_dict(self) -> dict[str, Any]:
        return {
            "adjudicator_version": self.adjudicator_version,
            "config_fingerprint": self.config_fingerprint,
            "weights": dict(self.weights),
            "reference_scales": dict(self.reference_scales),
            "score_floor": round(self.score_floor, 6),
            "adjudicated_lot_ids": list(self.ordered_lot_ids()),
            "profiles": [p.to_dict() for p in self.profiles],
        }


@dataclass(frozen=True)
class MarginAdjudicationInput:
    """裁决引擎的最小输入：货批、精排基础分与三类余量原始量。"""

    lot_id: str
    base_score: float
    tolerance_margin_hours: float
    oxygen_margin_mg_l: float
    radius_margin_km: float
    planned_kg: float = 0.0
    available_kg: float = 0.0
    pit_transit_loss_rate: float = 0.0
