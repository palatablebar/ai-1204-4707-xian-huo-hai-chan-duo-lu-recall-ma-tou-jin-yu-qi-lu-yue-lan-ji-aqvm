"""命令行入口：提供 demo、degraded、update-ban、update-stock、recall 与 audit 子命令。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Sequence

from seafood_recall_mesh.harbor_evidence.service import HarborEvidenceService


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _resolve_sample_dir(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    env_dir = os.environ.get("HARBOR_SAMPLE_DIR")
    if env_dir:
        return Path(env_dir)
    return _project_root() / "sample_data"


def _resolve_policy_path(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    env_path = os.environ.get("HARBOR_POLICY_PATH")
    if env_path:
        return Path(env_path)
    return _project_root() / "configs" / "harbor_policy.json"


def _resolve_db_path(explicit: str | None, ephemeral: bool = False) -> Path:
    if explicit:
        return Path(explicit)
    if ephemeral:
        tmp_dir = Path(tempfile.mkdtemp(prefix="harbor_mesh_"))
        return tmp_dir / "harbor_mesh.sqlite3"
    env_db = os.environ.get("HARBOR_DB_PATH")
    if env_db:
        return Path(env_db)
    return Path(tempfile.gettempdir()) / "seafood_recall_mesh_cli.sqlite3"


def run_demo(service: HarborEvidenceService, sample_dir: Path) -> dict[str, Any]:
    """执行端到端标准演示：双路召回 -> 缓存命中 -> 紧急赤潮禁令+缺氧更新 -> 缓存自动失效重算。"""
    base_req = {
        "raw_query": "东海 大黄花 500-900g 活鲜",
        "as_of": "2026-06-15T08:00:00Z",
        "buyer_lat": 30.2741,
        "buyer_lon": 120.1551,
        "max_delivery_km": 750.0,
        "min_order_kg": 10.0,
        "relevant_lot_ids": ["LOT-ND-012", "LOT-ND-002"],
    }
    first = service.execute_query(base_req, use_cache=True)
    second = service.execute_query(base_req, use_cache=True)

    update_pack_path = sample_dir / "moratorium_update_pack.json"
    with update_pack_path.open("r", encoding="utf-8") as fh:
        update_pack = json.load(fh)

    policy_updates = [
        service.fence_service.publish_order(order) for order in update_pack.get("orders", [])
    ]
    stock_updates = [
        service.fulfill_service.update_tank_stock(stock)
        for stock in update_pack.get("stock_updates", [])
    ]
    third = service.execute_query(base_req, use_cache=True)

    return {
        "mode": "demo",
        "step_1_initial_recall": {
            "status_code": first.rerank_result["status_code"],
            "cache_status": first.rerank_result["cache_status"],
            "released_lot_ids": list(first.audit_receipt.released_lot_ids),
            "moratorium_blocked": first.moratorium_report["blocked_lot_ids"],
            "receipt_id": first.audit_receipt.receipt_id,
            "receipt_verified": service.verify_receipt(first.audit_receipt),
            "metrics": first.rerank_result["metrics"],
        },
        "step_2_cached_repeat": {
            "status_code": second.rerank_result["status_code"],
            "cache_status": second.rerank_result["cache_status"],
            "released_lot_ids": list(second.audit_receipt.released_lot_ids),
        },
        "step_3_version_propagation": {
            "published_orders": len(policy_updates),
            "updated_tanks": len(stock_updates),
            "overlap_conflicts_detected": policy_updates[-1]["overlap_count"] if policy_updates else 0,
            "latest_digests": service.store.get_state_digests(),
        },
        "step_4_post_update_recall": {
            "status_code": third.rerank_result["status_code"],
            "cache_status": third.rerank_result["cache_status"],
            "released_lot_ids": list(third.audit_receipt.released_lot_ids),
            "reason_code_counts": third.audit_receipt.reason_code_counts,
            "receipt_id": third.audit_receipt.receipt_id,
            "receipt_verified": service.verify_receipt(third.audit_receipt),
        },
    }


def run_degraded(service: HarborEvidenceService, sample_dir: Path) -> dict[str, Any]:
    """执行脏数据与降级场景集：全禁渔拦截、开渔首秒边界、缺失时间戳与低溶氧告警、零匹配保护。"""
    dirty_path = sample_dir / "dirty_degraded_queries.json"
    with dirty_path.open("r", encoding="utf-8") as fh:
        doc = json.load(fh)

    results: list[dict[str, Any]] = []
    for scenario in doc.get("scenarios", []):
        env = service.execute_query(scenario, use_cache=False)
        results.append(
            {
                "scenario_id": scenario["scenario_id"],
                "description": scenario["description"],
                "status_code": env.rerank_result["status_code"],
                "released_lot_ids": list(env.audit_receipt.released_lot_ids),
                "reason_code_counts": env.audit_receipt.reason_code_counts,
                "warnings": list(env.audit_receipt.warnings),
                "metrics": env.rerank_result["metrics"],
                "receipt_verified": service.verify_receipt(env.audit_receipt),
            }
        )
    overlaps = service.fence_service.inspect_overlaps()
    return {
        "mode": "degraded",
        "scenario_count": len(results),
        "overlap_conflict_count": len(overlaps),
        "scenarios": results,
    }


def run_margin_demo(service: HarborEvidenceService) -> dict[str, Any]:
    """执行 M8 余量裁决标准场景：初始改判 -> 码头溶氧余量压到红线 -> 旧榜失效重判 -> 恢复回改。

    全程不使用任何人工开关；每一步的冷链折损都写入审计单，并通过与 `audit` 子命令
    相同的 ``get_receipt`` 入口回读同一批货批结果与 SHA-256 校验状态。
    """
    base_req = {
        "raw_query": "东海 大黄花 500-900g 活鲜",
        "as_of": "2026-06-15T08:00:00Z",
        "buyer_lat": 30.2741,
        "buyer_lon": 120.1551,
        "max_delivery_km": 750.0,
        "min_order_kg": 10.0,
    }

    def board_snapshot(env: Any) -> dict[str, Any]:
        rr = env.rerank_result
        receipt_dict = env.audit_receipt.to_dict()
        return {
            "status_code": rr["status_code"],
            "cache_status": rr["cache_status"],
            "receipt_id": env.audit_receipt.receipt_id,
            "receipt_verified": service.verify_receipt(env.audit_receipt),
            "legacy_merit_order": rr.get("margin_adjudication", {}).get(
                "legacy_merit_order_lot_ids", []
            ),
            "margin_adjudicated_order": [c["lot_id"] for c in rr["ranked"]],
            "margin_order_changed": rr.get("margin_adjudication", {}).get(
                "order_changed", False
            ),
            "ranked": [
                {
                    "final_rank": c["final_rank"],
                    "lot_id": c["lot_id"],
                    "merit_score": c["merit_score"],
                    "adjudication_score": c["final_score"],
                    "margin_score": c["margin_score"],
                    "safety_factor": c["margin_safety_factor"],
                    "risk_level": c["margin_risk_level"],
                    "tolerance_margin_hours": c["tolerance_margin_hours"],
                    "oxygen_margin_mg_l": c["oxygen_margin_mg_l"],
                    "radius_margin_km": c["radius_margin_km"],
                }
                for c in rr["ranked"]
            ],
            "cold_chain_losses": receipt_dict.get("cold_chain_losses", []),
        }

    first = service.execute_query(base_req, use_cache=True)
    step_initial = board_snapshot(first)

    shock = service.fulfill_service.update_tank_stock(
        {
            "tank_id": "TANK-ND-M5",
            "lot_id": "LOT-ND-012",
            "available_kg": 380.0,
            "oxygen_mg_l": 5.9,
            "tank_status": "active",
            "updated_at": "2026-06-15T07:55:00Z",
            "note": "码头余量特征变更：霞浦高氧池溶氧逼近 5.8mg/L 下限",
        }
    )
    shocked = service.execute_query(base_req, use_cache=True)
    step_shock = board_snapshot(shocked)
    shocked_receipt_id = shocked.audit_receipt.receipt_id

    # 从既有审计入口回读冲击后的同一批结果（等价 `audit --receipt-id` 与 GET /api/audit/{id}）
    readback = service.get_receipt(shocked_receipt_id)
    readback_verified = bool(readback is not None and service.verify_receipt(readback))
    readback_lot_ids = list((readback or {}).get("released_lot_ids", []))
    readback_loss_lots = [
        item["lot_id"] for item in (readback or {}).get("cold_chain_losses", [])
    ]

    restore = service.fulfill_service.update_tank_stock(
        {
            "tank_id": "TANK-ND-M5",
            "lot_id": "LOT-ND-012",
            "available_kg": 380.0,
            "oxygen_mg_l": 8.0,
            "tank_status": "active",
            "updated_at": "2026-06-15T08:30:00Z",
            "note": "增氧恢复，溶氧余量回到充沛区间",
        }
    )
    restored = service.execute_query(base_req, use_cache=True)
    step_restore = board_snapshot(restored)

    return {
        "mode": "margin-demo",
        "rule": "按耐受时长余量/溶氧余量/配送半径余量自动裁决，无人工开关",
        "step_1_initial_adjudication": step_initial,
        "step_2_margin_feature_change": {
            "stock_digest_after_shock": shock["state_digests"]["stock_digest"],
            "tank_id": shock["tank_id"],
            "lot_id": shock["lot_id"],
            "oxygen_mg_l": 5.9,
            "lot_min_oxygen_mg_l": 5.8,
        },
        "step_3_shock_rerank": step_shock,
        "step_4_audit_readback_via_existing_entry": {
            "receipt_id": shocked_receipt_id,
            "found": readback is not None,
            "verified": readback_verified,
            "released_lot_ids": readback_lot_ids,
            "cold_chain_loss_lot_ids": readback_loss_lots,
            "same_batch_as_board": readback_lot_ids
            == step_shock["margin_adjudicated_order"],
            "loss_record_count": len(readback_loss_lots),
        },
        "step_5_restore_rerank": {
            "stock_digest_after_restore": restore["state_digests"]["stock_digest"],
            "cache_status": step_restore["cache_status"],
            "margin_adjudicated_order": step_restore["margin_adjudicated_order"],
            "receipt_id": step_restore["receipt_id"],
            "receipt_verified": step_restore["receipt_verified"],
        },
        "digests": service.store.get_state_digests(),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seafood-recall-mesh",
        description="鲜活海产多路召回与码头禁渔期履约拦截引擎 CLI",
    )
    parser.add_argument("--db", default=None, help="SQLite 状态库路径")
    parser.add_argument("--sample-dir", default=None, help="样例数据目录路径")
    parser.add_argument("--policy", default=None, help="策略 JSON 配置路径")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("demo", help="运行完整双路召回、缓存命中与禁渔升级失效演示")
    sub.add_parser("degraded", help="运行脏数据、边界开渔首秒与全拦截降级场景演示")

    p_recall = sub.add_parser("recall", help="执行单次鲜活海产买家检索与履约过滤")
    p_recall.add_argument("--query", required=True, help="买家原始查询文本")
    p_recall.add_argument("--as-of", default=None, help="锁定履约 ISO-8601 时间点")
    p_recall.add_argument("--buyer-lat", type=float, default=None, help="买家收货纬度")
    p_recall.add_argument("--buyer-lon", type=float, default=None, help="买家收货经度")
    p_recall.add_argument("--max-km", type=float, default=None, help="最大冷链配送公里数")
    p_recall.add_argument("--min-kg", type=float, default=5.0, help="最小起订重量（公斤）")
    p_recall.add_argument("--wild-only", action="store_true", help="仅限野捕货批")
    p_recall.add_argument("--top-k", type=int, default=10, help="返回最大条数")
    p_recall.add_argument("--no-cache", action="store_true", help="跳过版本化缓存")

    p_ban = sub.add_parser("update-ban", help="发布或升级海域禁渔/限规格通告")
    p_ban.add_argument("--file", default=None, help="通告 JSON 文件路径（单条或含 orders 数组）")
    p_ban.add_argument("--order-id", default=None, help="通告编号")
    p_ban.add_argument("--version", type=int, default=1, help="通告版本号")
    p_ban.add_argument("--title", default="码头临时禁渔通告", help="通告标题")
    p_ban.add_argument("--sea-zone", default="东海", help="适用海域")
    p_ban.add_argument("--species", default="*", help="品种列表（逗号分隔或 *）")
    p_ban.add_argument("--origin", default="*", help="来源范围（wild/aquaculture/*）")
    p_ban.add_argument("--action", default="BLOCK", choices=["BLOCK", "ALLOW_EXEMPT"])
    p_ban.add_argument("--reason-code", default="MORATORIUM_ZONE_BAN")
    p_ban.add_argument("--priority", type=int, default=120)
    p_ban.add_argument("--start-at", default="2026-06-01T00:00:00Z")
    p_ban.add_argument("--end-at", default="2026-07-01T00:00:00Z")
    p_ban.add_argument("--min-weight-g", type=int, default=None)

    p_stock = sub.add_parser("update-stock", help="更新码头活水充氧池溶氧与库存快照")
    p_stock.add_argument("--tank-id", required=True, help="活水池编号")
    p_stock.add_argument("--lot-id", required=True, help="关联货批编号")
    p_stock.add_argument("--available-kg", type=float, required=True, help="当前可用活鲜公斤数")
    p_stock.add_argument("--oxygen-mg-l", type=float, required=True, help="实时溶氧量 mg/L")
    p_stock.add_argument("--status", default="active", choices=["active", "degraded", "expired", "offline"])
    p_stock.add_argument("--note", default="", help="变更备注")

    p_audit = sub.add_parser("audit", help="查询并校验已持久化的履约审计单（含冷链折损记录）")
    p_audit.add_argument("--receipt-id", default=None, help="指定审计单编号")
    p_audit.add_argument("--limit", type=int, default=10, help="最近审计单条数")

    sub.add_parser(
        "margin-demo",
        help="运行三余量裁决、码头余量变更失效改判与审计单同批回读演示",
    )

    p_losses = sub.add_parser("losses", help="按审计单号/货批号回读冷链折损记录")
    p_losses.add_argument("--receipt-id", default=None, help="指定审计单编号")
    p_losses.add_argument("--lot-id", default=None, help="指定货批编号")
    p_losses.add_argument("--limit", type=int, default=100, help="返回记录条数")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    ephemeral = args.command in {"demo", "degraded", "margin-demo"} and args.db is None
    db_path = _resolve_db_path(args.db, ephemeral=ephemeral)
    sample_dir = _resolve_sample_dir(args.sample_dir)
    policy_path = _resolve_policy_path(args.policy)

    service = HarborEvidenceService.build_default(
        db_path=db_path,
        sample_dir=sample_dir,
        policy_path=policy_path,
    )
    try:
        if args.command == "demo":
            output = run_demo(service, sample_dir)
        elif args.command == "degraded":
            output = run_degraded(service, sample_dir)
        elif args.command == "margin-demo":
            output = run_margin_demo(service)
        elif args.command == "recall":
            env = service.execute_query(
                {
                    "raw_query": args.query,
                    "as_of": args.as_of,
                    "buyer_lat": args.buyer_lat,
                    "buyer_lon": args.buyer_lon,
                    "max_delivery_km": args.max_km,
                    "min_order_kg": args.min_kg,
                    "wild_only": args.wild_only,
                    "top_k": args.top_k,
                },
                use_cache=not args.no_cache,
            )
            output = env.to_dict()
        elif args.command == "update-ban":
            if args.file:
                with Path(args.file).open("r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                orders = raw["orders"] if isinstance(raw, dict) and "orders" in raw else [raw]
                updates = [service.fence_service.publish_order(o) for o in orders]
                output = {"updated_count": len(updates), "last_result": updates[-1] if updates else {}}
            else:
                if not args.order_id:
                    parser.error("update-ban requires --order-id or --file")
                order = {
                    "order_id": args.order_id,
                    "version": args.version,
                    "title": args.title,
                    "sea_zone": args.sea_zone,
                    "species_scope": [s.strip() for s in args.species.split(",") if s.strip()],
                    "origin_scope": [s.strip() for s in args.origin.split(",") if s.strip()],
                    "gear_scope": ["*"],
                    "min_weight_g": args.min_weight_g,
                    "action": args.action,
                    "reason_code": args.reason_code,
                    "priority": args.priority,
                    "start_at": args.start_at,
                    "end_at": args.end_at,
                }
                output = service.fence_service.publish_order(order)
        elif args.command == "update-stock":
            output = service.fulfill_service.update_tank_stock(
                {
                    "tank_id": args.tank_id,
                    "lot_id": args.lot_id,
                    "available_kg": args.available_kg,
                    "oxygen_mg_l": args.oxygen_mg_l,
                    "tank_status": args.status,
                    "note": args.note,
                }
            )
        elif args.command == "audit":
            if args.receipt_id:
                rec = service.get_receipt(args.receipt_id)
                if rec is None:
                    output = {"found": False, "receipt_id": args.receipt_id}
                else:
                    output = {
                        "found": True,
                        "verified": service.verify_receipt(rec),
                        "receipt": rec,
                    }
            else:
                recs = service.list_receipts(limit=args.limit)
                output = {
                    "count": len(recs),
                    "receipts": [
                        {
                            "receipt_id": r["receipt_id"],
                            "query_id": r["query_id"],
                            "status_code": r["status_code"],
                            "cache_status": r["cache_status"],
                            "released_lot_ids": list(r.get("released_lot_ids", [])),
                            "cold_chain_loss_count": len(r.get("cold_chain_losses", [])),
                            "verified": service.verify_receipt(r),
                        }
                        for r in recs
                    ],
                }
        elif args.command == "losses":
            records = service.list_cold_chain_loss_records(
                receipt_id=args.receipt_id,
                lot_id=args.lot_id,
                limit=args.limit,
            )
            output = {
                "count": len(records),
                "receipt_id": args.receipt_id,
                "lot_id": args.lot_id,
                "loss_records": records,
            }
        else:
            parser.error(f"unknown command: {args.command}")
            return 2

        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    finally:
        service.store.close()


if __name__ == "__main__":
    sys.exit(main())
