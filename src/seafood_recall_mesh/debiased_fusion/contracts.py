"""M6 去偏重排契约：IPS 去偏候选、安全评测指标报告与最终重排响应。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from seafood_recall_mesh.margin_adjudication.contracts import ColdChainLossProjection


@dataclass(frozen=True)
class OfflineMetricsReport:
    """防除零离线排序评测指标（支持空相关集与空候选列表安全返回）。"""

    metric_status: str
    k: int
    ndcg_at_k: float
    mrr: float
    precision_at_k: float
    recall_at_k: float
    relevant_count: int
    ranked_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_status": self.metric_status,
            "k": self.k,
            "ndcg_at_k": round(self.ndcg_at_k, 6),
            "mrr": round(self.mrr, 6),
            "precision_at_k": round(self.precision_at_k, 6),
            "recall_at_k": round(self.recall_at_k, 6),
            "relevant_count": self.relevant_count,
            "ranked_count": self.ranked_count,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> OfflineMetricsReport:
        return cls(
            metric_status=str(raw["metric_status"]),
            k=int(raw["k"]),
            ndcg_at_k=float(raw["ndcg_at_k"]),
            mrr=float(raw["mrr"]),
            precision_at_k=float(raw["precision_at_k"]),
            recall_at_k=float(raw["recall_at_k"]),
            relevant_count=int(raw["relevant_count"]),
            ranked_count=int(raw["ranked_count"]),
        )


@dataclass(frozen=True)
class DebiasedCandidate:
    """经过 IPS 位置去偏、PIT 成活率加权、三余量裁决与稳定 Softmax 重排后的可履约货批。"""

    lot_id: str
    final_rank: int
    fused_score: float
    raw_pit_ctr: float
    ips_debiased_ctr: float
    avg_propensity: float
    pit_survival_rate: float
    final_score: float
    final_prob: float
    distance_km: float
    available_kg: float
    # M8 余量裁决可追溯字段（旧缓存反序列化时取默认值，保持向后兼容）
    merit_score: float = 0.0
    tolerance_margin_hours: float | None = None
    oxygen_margin_mg_l: float | None = None
    radius_margin_km: float | None = None
    tolerance_component: float = 0.0
    oxygen_component: float = 0.0
    radius_component: float = 0.0
    margin_score: float = 0.0
    margin_safety_factor: float = 1.0
    margin_risk_level: str = "COMFORTABLE"
    adjudication_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "lot_id": self.lot_id,
            "final_rank": self.final_rank,
            "fused_score": round(self.fused_score, 6),
            "raw_pit_ctr": round(self.raw_pit_ctr, 6),
            "ips_debiased_ctr": round(self.ips_debiased_ctr, 6),
            "avg_propensity": round(self.avg_propensity, 6),
            "pit_survival_rate": round(self.pit_survival_rate, 6),
            "final_score": round(self.final_score, 6),
            "final_prob": round(self.final_prob, 6),
            "distance_km": round(self.distance_km, 2),
            "available_kg": round(self.available_kg, 3),
            "merit_score": round(self.merit_score, 6),
            "tolerance_margin_hours": (
                None if self.tolerance_margin_hours is None else round(self.tolerance_margin_hours, 3)
            ),
            "oxygen_margin_mg_l": (
                None if self.oxygen_margin_mg_l is None else round(self.oxygen_margin_mg_l, 3)
            ),
            "radius_margin_km": (
                None if self.radius_margin_km is None else round(self.radius_margin_km, 2)
            ),
            "tolerance_component": round(self.tolerance_component, 6),
            "oxygen_component": round(self.oxygen_component, 6),
            "radius_component": round(self.radius_component, 6),
            "margin_score": round(self.margin_score, 6),
            "margin_safety_factor": round(self.margin_safety_factor, 6),
            "margin_risk_level": self.margin_risk_level,
            "adjudication_reason": self.adjudication_reason,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DebiasedCandidate:
        return cls(
            lot_id=str(raw["lot_id"]),
            final_rank=int(raw["final_rank"]),
            fused_score=float(raw["fused_score"]),
            raw_pit_ctr=float(raw["raw_pit_ctr"]),
            ips_debiased_ctr=float(raw["ips_debiased_ctr"]),
            avg_propensity=float(raw["avg_propensity"]),
            pit_survival_rate=float(raw["pit_survival_rate"]),
            final_score=float(raw["final_score"]),
            final_prob=float(raw["final_prob"]),
            distance_km=float(raw["distance_km"]),
            available_kg=float(raw["available_kg"]),
            merit_score=float(raw.get("merit_score", raw.get("final_score", 0.0))),
            tolerance_margin_hours=raw.get("tolerance_margin_hours"),
            oxygen_margin_mg_l=raw.get("oxygen_margin_mg_l"),
            radius_margin_km=raw.get("radius_margin_km"),
            tolerance_component=float(raw.get("tolerance_component", 0.0)),
            oxygen_component=float(raw.get("oxygen_component", 0.0)),
            radius_component=float(raw.get("radius_component", 0.0)),
            margin_score=float(raw.get("margin_score", 0.0)),
            margin_safety_factor=float(raw.get("margin_safety_factor", 1.0)),
            margin_risk_level=str(raw.get("margin_risk_level", "COMFORTABLE")),
            adjudication_reason=str(raw.get("adjudication_reason", "")),
        )


@dataclass(frozen=True)
class RerankResult:
    """最终重排候选池与安全状态、缓存命中标识、离线评测指标与余量裁决/折损产物。"""

    query_id: str
    as_of_ts: str
    status_code: str
    cache_status: str
    policy_digest: str
    stock_digest: str
    ranked: tuple[DebiasedCandidate, ...]
    metrics: OfflineMetricsReport
    status_message: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)
    margin_adjudication: dict[str, Any] = field(default_factory=dict)
    cold_chain_losses: tuple[ColdChainLossProjection, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "as_of_ts": self.as_of_ts,
            "status_code": self.status_code,
            "cache_status": self.cache_status,
            "policy_digest": self.policy_digest,
            "stock_digest": self.stock_digest,
            "ranked_count": len(self.ranked),
            "ranked": [c.to_dict() for c in self.ranked],
            "metrics": self.metrics.to_dict(),
            "status_message": self.status_message,
            "warnings": list(self.warnings),
            "margin_adjudication": dict(self.margin_adjudication),
            "cold_chain_losses": [loss.to_dict() for loss in self.cold_chain_losses],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any], cache_status: str) -> RerankResult:
        return cls(
            query_id=str(raw["query_id"]),
            as_of_ts=str(raw["as_of_ts"]),
            status_code=str(raw["status_code"]),
            cache_status=cache_status,
            policy_digest=str(raw["policy_digest"]),
            stock_digest=str(raw["stock_digest"]),
            ranked=tuple(DebiasedCandidate.from_dict(c) for c in raw.get("ranked", ())),
            metrics=OfflineMetricsReport.from_dict(raw["metrics"]),
            status_message=str(raw.get("status_message", "")),
            warnings=tuple(str(w) for w in raw.get("warnings", ())),
            margin_adjudication=dict(raw.get("margin_adjudication", {})),
            cold_chain_losses=tuple(
                ColdChainLossProjection.from_dict(item)
                for item in raw.get("cold_chain_losses", ())
            ),
        )
