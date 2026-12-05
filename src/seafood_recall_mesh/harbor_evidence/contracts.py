"""M7 审计归因契约：漏斗折损统计、拦截原因归因记录、可复核审计单与端到端信封。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FunnelHopStat:
    """检索与履约链路单个环节的候选输入、放行与折损统计。"""

    stage: str
    input_count: int
    output_count: int
    dropped_count: int
    drop_ratio: float
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "input_count": self.input_count,
            "output_count": self.output_count,
            "dropped_count": self.dropped_count,
            "drop_ratio": round(self.drop_ratio, 6),
            "note": self.note,
        }


@dataclass(frozen=True)
class DropAttribution:
    """单个被拦截或过滤货批的归因详情。"""

    lot_id: str
    stage: str
    reason_codes: tuple[str, ...]
    winning_order_id: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "lot_id": self.lot_id,
            "stage": self.stage,
            "reason_codes": list(self.reason_codes),
            "winning_order_id": self.winning_order_id,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ColdChainLossRecord:
    """单次冷链折损审计记录：与裁决榜单同批货批一一对应，随审计单持久化并可回读。"""

    loss_record_id: str
    receipt_id: str
    query_id: str
    lot_id: str
    final_rank: int
    record_kind: str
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "loss_record_id": self.loss_record_id,
            "record_id": self.loss_record_id,
            "receipt_id": self.receipt_id,
            "query_id": self.query_id,
            "lot_id": self.lot_id,
            "final_rank": self.final_rank,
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


@dataclass(frozen=True)
class HarborAuditReceipt:
    """带 SHA-256 完整性校验码的码头履约过滤审计单。"""

    receipt_id: str
    query_id: str
    raw_query: str
    as_of_ts: str
    status_code: str
    cache_status: str
    policy_digest: str
    stock_digest: str
    funnel_hops: tuple[FunnelHopStat, ...]
    drop_attributions: tuple[DropAttribution, ...]
    reason_code_counts: dict[str, int]
    overlap_conflict_count: int
    released_lot_ids: tuple[str, ...]
    checksum_sha256: str
    warnings: tuple[str, ...] = field(default_factory=tuple)
    cold_chain_losses: tuple[ColdChainLossRecord, ...] = field(default_factory=tuple)
    margin_adjudication: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "query_id": self.query_id,
            "raw_query": self.raw_query,
            "as_of_ts": self.as_of_ts,
            "status_code": self.status_code,
            "cache_status": self.cache_status,
            "policy_digest": self.policy_digest,
            "stock_digest": self.stock_digest,
            "funnel_hops": [h.to_dict() for h in self.funnel_hops],
            "drop_attributions": [d.to_dict() for d in self.drop_attributions],
            "reason_code_counts": dict(self.reason_code_counts),
            "overlap_conflict_count": self.overlap_conflict_count,
            "released_lot_ids": list(self.released_lot_ids),
            "warnings": list(self.warnings),
            "cold_chain_losses": [loss.to_dict() for loss in self.cold_chain_losses],
            "margin_adjudication": dict(self.margin_adjudication),
            "checksum_sha256": self.checksum_sha256,
        }


@dataclass(frozen=True)
class MeshExecutionEnvelope:
    """完整检索与履约拦截流水线的结构化输出信封。"""

    query: dict[str, Any]
    recall_summary: dict[str, Any]
    calibration_summary: dict[str, Any]
    moratorium_report: dict[str, Any]
    fulfillment_report: dict[str, Any]
    rerank_result: dict[str, Any]
    audit_receipt: HarborAuditReceipt

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "recall_summary": self.recall_summary,
            "calibration_summary": self.calibration_summary,
            "moratorium_report": self.moratorium_report,
            "fulfillment_report": self.fulfillment_report,
            "rerank_result": self.rerank_result,
            "audit_receipt": self.audit_receipt.to_dict(),
        }
