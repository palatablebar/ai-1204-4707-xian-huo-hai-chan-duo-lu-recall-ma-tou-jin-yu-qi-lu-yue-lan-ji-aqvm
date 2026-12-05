"""M8 余量裁决排位与冷链折损审计测试。

覆盖需求主线：
- 三余量（耐受时长/溶氧/配送半径）归一化与确定性裁决；
- 临近红线的远港爆品被余量裁决降级，而余量充沛的远港爆品排位不失真；
- 码头余量特征变更 -> 版本摘要刷新 -> 旧榜失效 -> 同一批货批按新余量改判并可回改；
- 每次冷链折损写入带 SHA-256 的审计单，并经既有 CLI/HTTP 审计入口回读同一批结果。
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from seafood_recall_mesh.cli import main as cli_main
from seafood_recall_mesh.harbor_evidence import HarborEvidenceService
from seafood_recall_mesh.margin_adjudication import (
    ColdChainLossProjection,
    MarginAdjudicator,
    MarginDimensions,
    MarginProfile,
    risk_level_for_score,
    smooth_margin_component,
)
from seafood_recall_mesh.margin_ranking import MarginRankingAdjudicator
from seafood_recall_mesh.server import dispatch_request


ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "configs" / "harbor_policy.json"
SAMPLE_DIR = ROOT / "sample_data"

CANONICAL_QUERY = {
    "raw_query": "东海 大黄花 500-900g 活鲜",
    "as_of": "2026-06-15T08:00:00Z",
    "buyer_lat": 30.2741,
    "buyer_lon": 120.1551,
    "max_delivery_km": 750.0,
    "min_order_kg": 10.0,
}

ND012_NEARLINE_O2 = {
    "tank_id": "TANK-ND-M5",
    "lot_id": "LOT-ND-012",
    "available_kg": 380.0,
    "oxygen_mg_l": 5.9,  # 下限 5.8 -> 溶氧余量仅 0.1 mg/L，但仍是可履约批次
    "tank_status": "active",
    "updated_at": "2026-06-15T07:55:00Z",
    "note": "dock oxygen margin shock",
}

ND012_RESTORED_O2 = {
    "tank_id": "TANK-ND-M5",
    "lot_id": "LOT-ND-012",
    "available_kg": 380.0,
    "oxygen_mg_l": 8.0,
    "tank_status": "active",
    "updated_at": "2026-06-15T08:30:00Z",
    "note": "oxygen restored",
}


def _dims(
    tm: float,
    om: float,
    rm: float,
    *,
    transit: float = 5.0,
    endurance: float = 20.0,
    oxy: float = 7.0,
    min_oxy: float = 6.0,
    dist: float = 300.0,
    radius: float = 600.0,
) -> MarginDimensions:
    return MarginDimensions(
        tolerance_margin_hours=tm,
        oxygen_margin_mg_l=om,
        radius_margin_km=rm,
        estimated_transit_hours=transit,
        endurance_hours=endurance,
        oxygen_mg_l=oxy,
        min_oxygen_mg_l=min_oxy,
        distance_km=dist,
        effective_radius_km=radius,
    )


class TestMarginAdjudicatorPure(unittest.TestCase):
    def setUp(self) -> None:
        self.adjudicator = MarginAdjudicator()

    def test_smooth_component_monotone_bounded_and_zero_at_redline(self) -> None:
        self.assertEqual(smooth_margin_component(0.0, 4.0), 0.0)
        self.assertAlmostEqual(smooth_margin_component(4.0, 4.0), 0.5, places=9)
        self.assertGreater(smooth_margin_component(20.0, 4.0), 0.8)
        seq = [smooth_margin_component(m, 1.0) for m in (0.0, 0.5, 1.0, 3.0, 10.0)]
        self.assertEqual(seq, sorted(seq))
        self.assertTrue(all(0.0 <= v <= 1.0 for v in seq))
        # 负余量防御性截断，不产生 NaN
        self.assertEqual(smooth_margin_component(-3.0, 4.0), 0.0)

    def test_risk_level_thresholds(self) -> None:
        self.assertEqual(risk_level_for_score(0.9), "COMFORTABLE")
        self.assertEqual(risk_level_for_score(0.6), "ADEQUATE")
        self.assertEqual(risk_level_for_score(0.4), "TIGHT")
        self.assertEqual(risk_level_for_score(0.1), "CRITICAL")

    def test_redline_far_hit_demoted_below_high_margin_near_lot(self) -> None:
        """核心叙事：高精排分但三余量逼近红线的远港爆品，必须被高余量近港批次反超。"""
        far_hot = ("LOT-FAR-HOT", 0.95, _dims(0.3, 0.08, 8.0))
        near_high_margin = ("LOT-NEAR-OK", 0.62, _dims(12.0, 1.8, 260.0))
        report = self.adjudicator.adjudicate([far_hot, near_high_margin])
        order = report.ordered_lot_ids()
        self.assertEqual(order[0], "LOT-NEAR-OK")
        by_lot = report.profile_by_lot()
        far = by_lot["LOT-FAR-HOT"]
        near = by_lot["LOT-NEAR-OK"]
        self.assertLess(far.margin_score, near.margin_score)
        self.assertLess(far.safety_factor, near.safety_factor)
        self.assertLess(far.adjudication_score, near.adjudication_score)
        self.assertIn(far.risk_level, {"TIGHT", "CRITICAL"})
        # 基础分顺序确实是远港爆品在前，证明改判来自余量裁决而非精排分
        self.assertGreater(far.base_score, near.base_score)

    def test_healthy_far_hit_keeps_leader_rank_without_distortion(self) -> None:
        """反失真约束：余量充沛的远港高相关爆品不应被近港批次的余量加权挤下首位。"""
        far_hit = ("LOT-FAR-STAR", 0.93, _dims(18.0, 1.6, 270.0))
        near_ok = ("LOT-NEAR-OK", 0.62, _dims(12.0, 1.8, 260.0))
        report = self.adjudicator.adjudicate([far_hit, near_ok])
        self.assertEqual(report.ordered_lot_ids()[0], "LOT-FAR-STAR")
        far = report.profile_by_lot()["LOT-FAR-STAR"]
        # 余量充沛（M≈0.67）时安全系数仍接近 0.8，远港爆品的成交价值不被余量权重抹平
        self.assertGreaterEqual(far.safety_factor, 0.75)
        self.assertGreater(far.adjudication_score, report.profile_by_lot()["LOT-NEAR-OK"].adjudication_score)
        self.assertEqual(far.risk_level, "ADEQUATE" if far.margin_score < 0.75 else "COMFORTABLE")

    def test_exact_redline_zero_margins_keeps_floor_and_critical(self) -> None:
        profile = self.adjudicator.build_profile("LOT-EDGE", 0.8, _dims(0.0, 0.0, 0.0))
        self.assertEqual(profile.margin_score, 0.0)
        self.assertEqual(profile.bottleneck_score, 0.0)
        self.assertAlmostEqual(profile.safety_factor, self.adjudicator.score_floor, places=9)
        self.assertEqual(profile.risk_level, "CRITICAL")
        self.assertAlmostEqual(
            profile.adjudication_score, 0.8 * self.adjudicator.score_floor, places=9
        )

    def test_negative_margins_do_not_crash_and_clamp_components(self) -> None:
        profile = self.adjudicator.build_profile("LOT-BAD", 0.7, _dims(-1.0, -0.2, -50.0))
        self.assertEqual(profile.tolerance_component, 0.0)
        self.assertEqual(profile.oxygen_component, 0.0)
        self.assertEqual(profile.radius_component, 0.0)
        self.assertEqual(profile.risk_level, "CRITICAL")

    def test_deterministic_tie_break_by_lot_id(self) -> None:
        dims = _dims(10.0, 1.5, 200.0)
        report = self.adjudicator.adjudicate(
            [("LOT-B", 0.5, dims), ("LOT-A", 0.5, dims), ("LOT-C", 0.5, dims)]
        )
        self.assertEqual(report.ordered_lot_ids(), ("LOT-A", "LOT-B", "LOT-C"))
        again = MarginAdjudicator().adjudicate(
            [("LOT-C", 0.5, dims), ("LOT-A", 0.5, dims), ("LOT-B", 0.5, dims)]
        )
        self.assertEqual(again.ordered_lot_ids(), report.ordered_lot_ids())

    def test_custom_weights_normalized_and_fingerprint_stable(self) -> None:
        cfg = {
            "duration_weight": 1.0,
            "oxygen_weight": 1.0,
            "radius_weight": 1.0,
            "score_floor": 0.4,
            "duration_ref_hours": 2.0,
        }
        a = MarginAdjudicator(cfg)
        b = MarginAdjudicator(dict(cfg))
        self.assertAlmostEqual(a.duration_weight, 1 / 3, places=9)
        self.assertEqual(a.config_fingerprint, b.config_fingerprint)
        self.assertNotEqual(a.config_fingerprint, MarginAdjudicator().config_fingerprint)

    def test_loss_projection_grows_under_thin_margins(self) -> None:
        comfortable = self.adjudicator.build_profile(
            "LOT-OK", 0.8, _dims(18.0, 1.8, 280.0)
        )
        tight = self.adjudicator.build_profile("LOT-TIGHT", 0.8, _dims(0.3, 0.08, 8.0))
        loss_ok = self.adjudicator.project_cold_chain_loss(
            lot_id="LOT-OK",
            planned_kg=100.0,
            available_kg=300.0,
            pit_transit_loss_rate=0.04,
            profile=comfortable,
        )
        loss_tight = self.adjudicator.project_cold_chain_loss(
            lot_id="LOT-TIGHT",
            planned_kg=100.0,
            available_kg=300.0,
            pit_transit_loss_rate=0.04,
            profile=tight,
        )
        self.assertIsInstance(loss_ok, ColdChainLossProjection)
        self.assertGreater(loss_tight.projected_loss_rate, loss_ok.projected_loss_rate)
        self.assertGreater(loss_tight.estimated_loss_kg, loss_ok.estimated_loss_kg)
        self.assertGreater(loss_tight.margin_risk_multiplier, loss_ok.margin_risk_multiplier)
        self.assertLessEqual(loss_tight.projected_loss_rate, 0.95)
        # 充沛余量时预测率回归 PIT 经验折损率（乘子接近 1）
        self.assertAlmostEqual(loss_ok.projected_loss_rate, 0.04 * loss_ok.margin_risk_multiplier, places=6)

    def test_alias_package_and_shim_export_same_engine(self) -> None:
        from seafood_recall_mesh.debiased_fusion.margin_adjudicator import (
            MarginAdjudicator as ShimAdjudicator,
        )

        self.assertIs(MarginRankingAdjudicator, MarginAdjudicator)
        self.assertIs(ShimAdjudicator, MarginAdjudicator)
        self.assertIsInstance(MarginAdjudicator(), MarginAdjudicator)
        profile = MarginProfile(
            lot_id="X",
            dimensions=_dims(1, 1, 1),
            tolerance_component=0.5,
            oxygen_component=0.5,
            radius_component=0.5,
            margin_score=0.5,
            bottleneck_score=0.5,
            safety_factor=0.775,
            risk_level="ADEQUATE",
            base_score=0.8,
            adjudication_score=0.62,
        )
        restored = MarginProfile.from_dict(profile.to_dict())
        self.assertEqual(restored.lot_id, "X")
        self.assertAlmostEqual(restored.adjudication_score, 0.62, places=6)


class TestMarginAdjudicationEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "margin_e2e.sqlite3"
        self.service = HarborEvidenceService.build_default(
            db_path=self.db_path,
            sample_dir=SAMPLE_DIR,
            policy_path=POLICY_PATH,
        )

    def tearDown(self) -> None:
        self.service.store.close()
        self.tmp.cleanup()

    def _recall(self, use_cache: bool = True) -> object:
        return self.service.execute_query(dict(CANONICAL_QUERY), use_cache=use_cache)

    def test_initial_board_is_adjudicated_by_margins_not_legacy_merit(self) -> None:
        env = self._recall()
        rr = env.rerank_result
        self.assertEqual(rr["status_code"], "OK")
        self.assertEqual(rr["cache_status"], "CACHE_MISS")
        order = [c["lot_id"] for c in rr["ranked"]]
        # 旧精排 merit 顺序为 ND-002 -> ND-012；ND-012 三项余量均更优，裁决后反超居首
        self.assertEqual(order, ["LOT-ND-012", "LOT-ND-002"])
        summary = rr["margin_adjudication"]
        self.assertTrue(summary["order_changed"])
        self.assertEqual(summary["legacy_merit_order_lot_ids"], ["LOT-ND-002", "LOT-ND-012"])
        self.assertEqual(summary["margin_adjudicated_order_lot_ids"], order)
        top = rr["ranked"][0]
        self.assertGreater(top["margin_score"], rr["ranked"][1]["margin_score"])
        for key in (
            "tolerance_margin_hours",
            "oxygen_margin_mg_l",
            "radius_margin_km",
            "margin_safety_factor",
            "margin_risk_level",
            "adjudication_reason",
        ):
            self.assertIn(key, top)
        self.assertAlmostEqual(top["oxygen_margin_mg_l"], 2.2, places=2)

    def test_repeat_query_hits_cache_and_keeps_same_board(self) -> None:
        first = self._recall()
        second = self._recall()
        self.assertEqual(second.rerank_result["cache_status"], "CACHE_HIT")
        self.assertEqual(
            [c["lot_id"] for c in second.rerank_result["ranked"]],
            [c["lot_id"] for c in first.rerank_result["ranked"]],
        )
        # 缓存回读的榜单仍带余量裁决字段与折损记录
        self.assertTrue(second.rerank_result["margin_adjudication"])
        self.assertEqual(len(second.rerank_result["cold_chain_losses"]), 2)

    def test_dock_margin_change_invalidates_old_board_and_readjudicates_same_batches(self) -> None:
        first = self._recall()
        self.assertEqual(
            [c["lot_id"] for c in first.rerank_result["ranked"]],
            ["LOT-ND-012", "LOT-ND-002"],
        )

        update_res = self.service.fulfill_service.update_tank_stock(dict(ND012_NEARLINE_O2))
        self.assertIn("stock_digest", update_res["state_digests"])

        shocked = self._recall()
        rr = shocked.rerank_result
        self.assertEqual(rr["cache_status"], "CACHE_INVALIDATED_VERSION_CHANGE")
        # 同一批货批（集合不变），但余量改判后逼近红线的 ND-012 降到第二
        self.assertEqual({c["lot_id"] for c in rr["ranked"]}, {"LOT-ND-012", "LOT-ND-002"})
        self.assertEqual([c["lot_id"] for c in rr["ranked"]], ["LOT-ND-002", "LOT-ND-012"])
        nd012 = next(c for c in rr["ranked"] if c["lot_id"] == "LOT-ND-012")
        self.assertAlmostEqual(nd012["oxygen_margin_mg_l"], 0.1, places=3)
        self.assertEqual(nd012["margin_risk_level"], "TIGHT")
        self.assertLess(nd012["margin_score"], 0.5)
        self.assertTrue(any(w.startswith("MARGIN_RISK_TIGHT:LOT-ND-012") for w in rr["warnings"]))
        # 折损预测随薄余量放大（该批 PIT 历史运输折损率为 2%）
        loss_by_lot = {l.lot_id: l for l in shocked.audit_receipt.cold_chain_losses}
        self.assertGreater(loss_by_lot["LOT-ND-012"].projected_loss_rate, 0.02)

        restored = self.service.fulfill_service.update_tank_stock(dict(ND012_RESTORED_O2))
        self.assertNotEqual(
            update_res["state_digests"]["stock_digest"],
            restored["state_digests"]["stock_digest"],
        )
        third = self._recall()
        self.assertEqual(third.rerank_result["cache_status"], "CACHE_INVALIDATED_VERSION_CHANGE")
        self.assertEqual(
            [c["lot_id"] for c in third.rerank_result["ranked"]],
            ["LOT-ND-012", "LOT-ND-002"],
        )
        nd012_back = next(
            c for c in third.rerank_result["ranked"] if c["lot_id"] == "LOT-ND-012"
        )
        self.assertEqual(nd012_back["margin_risk_level"], "ADEQUATE")

    def test_http_tank_margin_update_drives_invalidation_flip_and_audit_readback(self) -> None:
        query_body = json.dumps(dict(CANONICAL_QUERY)).encode("utf-8")
        code, r1 = dispatch_request(self.service, "POST", "/api/recall", query_body)
        self.assertEqual(code, 200)
        self.assertEqual(
            [c["lot_id"] for c in r1["rerank_result"]["ranked"]],
            ["LOT-ND-012", "LOT-ND-002"],
        )

        stock_body = json.dumps(dict(ND012_NEARLINE_O2)).encode("utf-8")
        code, upd = dispatch_request(self.service, "POST", "/api/tanks/stock", stock_body)
        self.assertEqual(code, 200)
        self.assertIn("state_digests", upd)

        code, r2 = dispatch_request(self.service, "POST", "/api/recall", query_body)
        self.assertEqual(code, 200)
        self.assertEqual(
            r2["rerank_result"]["cache_status"], "CACHE_INVALIDATED_VERSION_CHANGE"
        )
        self.assertEqual(
            [c["lot_id"] for c in r2["rerank_result"]["ranked"]],
            ["LOT-ND-002", "LOT-ND-012"],
        )

        rid = r2["audit_receipt"]["receipt_id"]
        code, audit = dispatch_request(self.service, "GET", f"/api/audit/{rid}")
        self.assertEqual(code, 200)
        self.assertTrue(audit["verified"])
        self.assertEqual(
            [l["lot_id"] for l in audit["receipt"]["cold_chain_losses"]],
            ["LOT-ND-002", "LOT-ND-012"],
        )

    def test_cold_chain_losses_persisted_in_receipt_and_read_back_via_existing_entries(self) -> None:
        first_env = self._recall()
        first_rid = first_env.audit_receipt.receipt_id
        self.assertEqual(
            tuple(first_env.audit_receipt.released_lot_ids),
            ("LOT-ND-012", "LOT-ND-002"),
        )

        self.service.fulfill_service.update_tank_stock(dict(ND012_NEARLINE_O2))
        env = self._recall()
        rid = env.audit_receipt.receipt_id
        board_lots = list(env.audit_receipt.released_lot_ids)

        # 0) 特征变更前的旧审计单仍可原样回读：审计留痕不可变，旧榜结果不被新榜覆盖
        old_loaded = self.service.get_receipt(first_rid)
        self.assertIsNotNone(old_loaded)
        assert old_loaded is not None
        self.assertTrue(self.service.verify_receipt(old_loaded))
        self.assertEqual(
            old_loaded["released_lot_ids"], ["LOT-ND-012", "LOT-ND-002"]
        )
        self.assertEqual(
            [l["lot_id"] for l in old_loaded["cold_chain_losses"]],
            ["LOT-ND-012", "LOT-ND-002"],
        )

        # 1) 审计单对象与持久化 JSON 均含与榜单同批的折损记录，且校验码有效
        receipt_dict = env.audit_receipt.to_dict()
        self.assertEqual(
            [item["lot_id"] for item in receipt_dict["cold_chain_losses"]],
            board_lots,
        )
        for item in receipt_dict["cold_chain_losses"]:
            self.assertTrue(item["loss_record_id"].startswith("CCL-"))
            self.assertEqual(item["receipt_id"], rid)
            self.assertGreaterEqual(item["estimated_loss_kg"], 0.0)
            self.assertGreaterEqual(item["projected_loss_rate"], 0.0)
            self.assertLessEqual(item["projected_loss_rate"], 1.0)
            self.assertIn("tolerance_margin_hours", item)
            self.assertIn("oxygen_margin_mg_l", item)
            self.assertIn("radius_margin_km", item)
        self.assertTrue(self.service.verify_receipt(env.audit_receipt))

        # 2) 从既有审计回读入口（service.get_receipt，CLI audit / HTTP /api/audit 同源）回读同一批
        loaded = self.service.get_receipt(rid)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertTrue(self.service.verify_receipt(loaded))
        self.assertEqual(loaded["released_lot_ids"], board_lots)
        self.assertEqual(
            [item["lot_id"] for item in loaded["cold_chain_losses"]],
            board_lots,
        )
        # 审计单同时携带裁决对照（旧 merit 榜 vs 余量裁决榜）与参数指纹
        self.assertEqual(
            loaded["margin_adjudication"]["margin_adjudicated_order_lot_ids"],
            board_lots,
        )
        self.assertIn(
            "legacy_merit_order_lot_ids", loaded["margin_adjudication"]
        )
        self.assertTrue(loaded["margin_adjudication"]["config_fingerprint"])

        # 3) 独立折损表可按单号/货批回读
        rows = self.service.list_cold_chain_loss_records(receipt_id=rid)
        self.assertEqual({r["lot_id"] for r in rows}, set(board_lots))
        self.assertEqual(
            len(self.service.list_cold_chain_loss_records(lot_id="LOT-ND-012")),
            2,  # 初始单与冲击单各一条
        )

        # 4) 既有 HTTP 审计入口回读
        code, audit_body = dispatch_request(self.service, "GET", f"/api/audit/{rid}")
        self.assertEqual(code, 200)
        self.assertTrue(audit_body["verified"])
        self.assertEqual(
            [l["lot_id"] for l in audit_body["receipt"]["cold_chain_losses"]],
            board_lots,
        )
        code, audits = dispatch_request(self.service, "GET", "/api/audits?limit=10")
        self.assertEqual(code, 200)
        summary = next(r for r in audits["receipts"] if r["receipt_id"] == rid)
        self.assertEqual(summary["cold_chain_loss_count"], len(board_lots))

        # 5) 折损记录查询路由
        code, losses_body = dispatch_request(
            self.service, "GET", f"/api/cold-chain/losses?receipt_id={rid}"
        )
        self.assertEqual(code, 200)
        self.assertEqual(losses_body["count"], len(board_lots))

        # 6) 篡改任一折损字段都会破坏 SHA-256 校验
        tampered = dict(loaded)
        tampered["cold_chain_losses"] = [dict(item) for item in loaded["cold_chain_losses"]]
        tampered["cold_chain_losses"][0]["estimated_loss_kg"] = 9999.0
        self.assertFalse(self.service.verify_receipt(tampered))

    def test_cli_audit_entry_reads_back_same_batch_losses(self) -> None:
        cli_db = str(Path(self.tmp.name) / "cli_margin_audit.sqlite3")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli_main(
                [
                    "--db",
                    cli_db,
                    "recall",
                    "--query",
                    CANONICAL_QUERY["raw_query"],
                    "--as-of",
                    CANONICAL_QUERY["as_of"],
                    "--buyer-lat",
                    str(CANONICAL_QUERY["buyer_lat"]),
                    "--buyer-lon",
                    str(CANONICAL_QUERY["buyer_lon"]),
                    "--max-km",
                    str(CANONICAL_QUERY["max_delivery_km"]),
                    "--min-kg",
                    str(CANONICAL_QUERY["min_order_kg"]),
                ]
            )
        self.assertEqual(code, 0)
        recall_out = json.loads(buf.getvalue())
        rid = recall_out["audit_receipt"]["receipt_id"]
        board = recall_out["audit_receipt"]["released_lot_ids"]
        self.assertEqual(
            [c["lot_id"] for c in recall_out["rerank_result"]["ranked"]], board
        )

        audit_buf = io.StringIO()
        with contextlib.redirect_stdout(audit_buf):
            code = cli_main(["--db", cli_db, "audit", "--receipt-id", rid])
        self.assertEqual(code, 0)
        audit_out = json.loads(audit_buf.getvalue())
        self.assertTrue(audit_out["found"])
        self.assertTrue(audit_out["verified"])
        self.assertEqual(
            [l["lot_id"] for l in audit_out["receipt"]["cold_chain_losses"]], board
        )

        losses_buf = io.StringIO()
        with contextlib.redirect_stdout(losses_buf):
            code = cli_main(["--db", cli_db, "losses", "--receipt-id", rid])
        self.assertEqual(code, 0)
        losses_out = json.loads(losses_buf.getvalue())
        self.assertEqual(losses_out["count"], len(board))

    def test_cli_margin_demo_subcommand_reports_full_loop(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli_main(["margin-demo"])
        self.assertEqual(code, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["mode"], "margin-demo")
        self.assertEqual(
            out["step_1_initial_adjudication"]["margin_adjudicated_order"],
            ["LOT-ND-012", "LOT-ND-002"],
        )
        shock = out["step_3_shock_rerank"]
        self.assertEqual(shock["cache_status"], "CACHE_INVALIDATED_VERSION_CHANGE")
        self.assertEqual(
            shock["margin_adjudicated_order"], ["LOT-ND-002", "LOT-ND-012"]
        )
        readback = out["step_4_audit_readback_via_existing_entry"]
        self.assertTrue(readback["found"])
        self.assertTrue(readback["verified"])
        self.assertTrue(readback["same_batch_as_board"])
        self.assertEqual(readback["cold_chain_loss_lot_ids"], ["LOT-ND-002", "LOT-ND-012"])
        self.assertEqual(
            out["step_5_restore_rerank"]["margin_adjudicated_order"],
            ["LOT-ND-012", "LOT-ND-002"],
        )


if __name__ == "__main__":
    unittest.main()
