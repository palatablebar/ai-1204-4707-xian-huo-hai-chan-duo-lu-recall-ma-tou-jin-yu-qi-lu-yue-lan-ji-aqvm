"""多跳候选漏斗折损归因计算、原因码汇总与审计单 SHA-256 完整性签验引擎。"""

from __future__ import annotations

from collections import Counter
import hashlib
import json
from typing import Any

from seafood_recall_mesh.catch_query.contracts import NormalizedCatchQuery
from seafood_recall_mesh.debiased_fusion.contracts import RerankResult
from seafood_recall_mesh.dual_retriever.contracts import DualRecallBundle
from seafood_recall_mesh.harbor_evidence.contracts import (
    ColdChainLossRecord,
    DropAttribution,
    FunnelHopStat,
    HarborAuditReceipt,
)
from seafood_recall_mesh.moratorium_fence.contracts import FenceBatchReport
from seafood_recall_mesh.oxygen_fulfill.contracts import FulfillmentBatchReport
from seafood_recall_mesh.score_calibrator.contracts import CalibrationResult


def _safe_drop_ratio(input_count: int, dropped_count: int) -> float:
    if input_count <= 0:
        return 0.0
    return max(0.0, min(1.0, dropped_count / float(input_count)))


def compute_receipt_checksum(receipt_body: dict[str, Any]) -> str:
    """对去除 checksum_sha256 后的审计主体计算确定性 SHA-256 摘要。"""
    unsigned = {k: v for k, v in receipt_body.items() if k != "checksum_sha256"}
    canonical = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_receipt_integrity(receipt_dict: dict[str, Any]) -> bool:
    """核验持久化审计单的 SHA-256 校验码是否与内容一致（防篡改）。"""
    recorded = str(receipt_dict.get("checksum_sha256", ""))
    if not recorded:
        return False
    expected = compute_receipt_checksum(receipt_dict)
    return recorded == expected


class HarborAuditor:
    """构造多跳漏斗统计、原因码清单和带签名校验码的履约审计单。"""

    def build_receipt(
        self,
        query: NormalizedCatchQuery,
        recall_bundle: DualRecallBundle | None,
        calibration: CalibrationResult | None,
        fence: FenceBatchReport | None,
        fulfillment: FulfillmentBatchReport | None,
        rerank: RerankResult,
    ) -> HarborAuditReceipt:
        hops: list[FunnelHopStat] = []
        drops: list[DropAttribution] = []
        reason_counter: Counter[str] = Counter()

        if recall_bundle is not None and calibration is not None and fence is not None and fulfillment is not None:
            catalog_n = recall_bundle.catalog_size
            union_n = len(recall_bundle.union_lot_ids)
            hops.append(
                FunnelHopStat(
                    stage="dual_retriever",
                    input_count=catalog_n,
                    output_count=union_n,
                    dropped_count=max(0, catalog_n - union_n),
                    drop_ratio=_safe_drop_ratio(catalog_n, max(0, catalog_n - union_n)),
                    note=f"lexical={len(recall_bundle.lexical_hits)}, vector={len(recall_bundle.vector_hits)}",
                )
            )
            cal_n = len(calibration.candidates)
            hops.append(
                FunnelHopStat(
                    stage="score_calibrator",
                    input_count=union_n,
                    output_count=cal_n,
                    dropped_count=max(0, union_n - cal_n),
                    drop_ratio=_safe_drop_ratio(union_n, max(0, union_n - cal_n)),
                    note=f"nonfinite_sanitized={calibration.sanitized_nonfinite_count}",
                )
            )
            fence_pass = len(fence.passed_lot_ids)
            fence_drop = len(fence.blocked_lot_ids)
            hops.append(
                FunnelHopStat(
                    stage="moratorium_fence",
                    input_count=cal_n,
                    output_count=fence_pass,
                    dropped_count=fence_drop,
                    drop_ratio=_safe_drop_ratio(cal_n, fence_drop),
                    note=f"overlaps={len(fence.overlap_conflicts)}",
                )
            )
            for verdict in fence.verdicts:
                if not verdict.allowed:
                    drops.append(
                        DropAttribution(
                            lot_id=verdict.lot_id,
                            stage="moratorium_fence",
                            reason_codes=(verdict.reason_code,),
                            winning_order_id=verdict.winning_order_id,
                            detail=verdict.explanation,
                        )
                    )
                    reason_counter[verdict.reason_code] += 1

            ful_pass = len(fulfillment.passed_lot_ids)
            ful_drop = len(fulfillment.rejected_lot_ids)
            hops.append(
                FunnelHopStat(
                    stage="oxygen_fulfill",
                    input_count=fence_pass,
                    output_count=ful_pass,
                    dropped_count=ful_drop,
                    drop_ratio=_safe_drop_ratio(fence_pass, ful_drop),
                    note=f"stock_digest={fulfillment.stock_digest}",
                )
            )
            for fv in fulfillment.verdicts:
                if not fv.fulfillable:
                    drops.append(
                        DropAttribution(
                            lot_id=fv.lot_id,
                            stage="oxygen_fulfill",
                            reason_codes=fv.reason_codes,
                            winning_order_id=None,
                            detail=(
                                f"tank={fv.tank_id} status={fv.tank_status} "
                                f"O2={fv.oxygen_mg_l}mg/L avail={fv.available_kg}kg dist={fv.distance_km:.1f}km"
                            ),
                        )
                    )
                    for rc in fv.reason_codes:
                        reason_counter[rc] += 1

            ranked_n = len(rerank.ranked)
            top_cut = max(0, ful_pass - ranked_n)
            hops.append(
                FunnelHopStat(
                    stage="debiased_fusion",
                    input_count=ful_pass,
                    output_count=ranked_n,
                    dropped_count=top_cut,
                    drop_ratio=_safe_drop_ratio(ful_pass, top_cut),
                    note=f"cache={rerank.cache_status}, status={rerank.status_code}",
                )
            )
            overlap_count = len(fence.overlap_conflicts)
        else:
            ranked_n = len(rerank.ranked)
            hops.append(
                FunnelHopStat(
                    stage="debiased_fusion_cache",
                    input_count=ranked_n,
                    output_count=ranked_n,
                    dropped_count=0,
                    drop_ratio=0.0,
                    note=f"served_from_versioned_cache={rerank.cache_status}",
                )
            )
            overlap_count = 0

        released = tuple(c.lot_id for c in rerank.ranked)
        rank_by_lot = {c.lot_id: c.final_rank for c in rerank.ranked}
        id_seed = (
            f"{query.query_id}|{query.as_of_ts}|{rerank.policy_digest}|"
            f"{rerank.stock_digest}|{rerank.cache_status}|{','.join(released)}"
        )
        receipt_id = f"AUD-{hashlib.sha256(id_seed.encode('utf-8')).hexdigest()[:12].upper()}"

        # M8：把重排阶段的冷链折损预测落为带单号的审计记录，与榜单同批货批一一对应。
        cold_loss_records: list[ColdChainLossRecord] = []
        for projection in rerank.cold_chain_losses:
            loss_seed = f"{receipt_id}|{projection.lot_id}"
            loss_record_id = (
                f"CCL-{hashlib.sha256(loss_seed.encode('utf-8')).hexdigest()[:12].upper()}"
            )
            cold_loss_records.append(
                ColdChainLossRecord(
                    loss_record_id=loss_record_id,
                    receipt_id=receipt_id,
                    query_id=query.query_id,
                    lot_id=projection.lot_id,
                    final_rank=rank_by_lot.get(projection.lot_id, 0),
                    record_kind=projection.record_kind,
                    planned_kg=projection.planned_kg,
                    available_kg=projection.available_kg,
                    pit_transit_loss_rate=projection.pit_transit_loss_rate,
                    margin_risk_multiplier=projection.margin_risk_multiplier,
                    projected_loss_rate=projection.projected_loss_rate,
                    estimated_loss_kg=projection.estimated_loss_kg,
                    margin_score=projection.margin_score,
                    risk_level=projection.risk_level,
                    tolerance_margin_hours=projection.tolerance_margin_hours,
                    oxygen_margin_mg_l=projection.oxygen_margin_mg_l,
                    radius_margin_km=projection.radius_margin_km,
                )
            )
        cold_loss_dicts = [record.to_dict() for record in cold_loss_records]

        body = {
            "receipt_id": receipt_id,
            "query_id": query.query_id,
            "raw_query": query.raw_query,
            "as_of_ts": query.as_of_ts,
            "status_code": rerank.status_code,
            "cache_status": rerank.cache_status,
            "policy_digest": rerank.policy_digest,
            "stock_digest": rerank.stock_digest,
            "funnel_hops": [h.to_dict() for h in hops],
            "drop_attributions": [d.to_dict() for d in drops],
            "reason_code_counts": dict(sorted(reason_counter.items())),
            "overlap_conflict_count": overlap_count,
            "released_lot_ids": list(released),
            "warnings": list(rerank.warnings),
            "cold_chain_losses": cold_loss_dicts,
            "margin_adjudication": dict(rerank.margin_adjudication),
        }
        checksum = compute_receipt_checksum(body)
        return HarborAuditReceipt(
            receipt_id=receipt_id,
            query_id=query.query_id,
            raw_query=query.raw_query,
            as_of_ts=query.as_of_ts,
            status_code=rerank.status_code,
            cache_status=rerank.cache_status,
            policy_digest=rerank.policy_digest,
            stock_digest=rerank.stock_digest,
            funnel_hops=tuple(hops),
            drop_attributions=tuple(drops),
            reason_code_counts=dict(sorted(reason_counter.items())),
            overlap_conflict_count=overlap_count,
            released_lot_ids=released,
            checksum_sha256=checksum,
            warnings=rerank.warnings,
            cold_chain_losses=tuple(cold_loss_records),
            margin_adjudication=dict(rerank.margin_adjudication),
        )
