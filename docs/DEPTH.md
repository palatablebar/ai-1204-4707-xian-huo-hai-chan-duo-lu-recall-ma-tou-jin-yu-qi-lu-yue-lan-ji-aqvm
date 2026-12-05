# 鲜活海产多路召回与码头禁渔期履约拦截引擎 — 工程深度登记

- 领域：AI/ML - 搜索与推荐
- 规模：精简
- 运行形态：CLI/API（纯 Python 3.11 标准库，SQLite WAL 版本化状态持久化）
- 主业务对象与产出：鲜活海产买家检索流 → 校准融合候选池与禁渔活鲜履约过滤单

## 功能模块

| 编号 | 模块名称 | 核心职责 | 核心文件 | 独立测试 |
| --- | --- | --- | --- | --- |
| M1 | 查询解析与时点锁定 (`catch_query`) | 买家品种俗名归一、海域与克重规格解析、冷链意图向量构造与履约时点锁定 | `src/seafood_recall_mesh/catch_query/contracts.py` `src/seafood_recall_mesh/catch_query/parser.py` `src/seafood_recall_mesh/catch_query/service.py` | `tests/test_catch_query.py` |
| M2 | 词法与属性双路召回 (`dual_retriever`) | 多字段加权 BM25F 词法倒排与 8 维活鲜冷链属性余弦向量双路召回 | `src/seafood_recall_mesh/dual_retriever/contracts.py` `src/seafood_recall_mesh/dual_retriever/index_engine.py` `src/seafood_recall_mesh/dual_retriever/service.py` | `tests/test_dual_retriever.py` |
| M3 | 异构分数校准融合 (`score_calibrator`) | RRF 与经验分位数尺度不变融合、极端分数平移不变 LogSumExp 与 Softmax 归一化 | `src/seafood_recall_mesh/score_calibrator/contracts.py` `src/seafood_recall_mesh/score_calibrator/calibrator.py` `src/seafood_recall_mesh/score_calibrator/service.py` | `tests/test_score_calibrator.py` |
| M4 | 禁渔期多令优先级裁决 (`moratorium_fence`) | 半开时间窗 `[start, end)` 判定、多条禁渔/限规格/豁免令顺序无关显式优先级仲裁与重叠检测 | `src/seafood_recall_mesh/moratorium_fence/contracts.py` `src/seafood_recall_mesh/moratorium_fence/fence_engine.py` `src/seafood_recall_mesh/moratorium_fence/service.py` | `tests/test_moratorium_fence.py` |
| M5 | 活水充氧池履约与时点特征 (`oxygen_fulfill`) | 码头活水充氧池溶氧与库存硬过滤、Haversine 配送半径校验与严格 Point-in-Time 成活率特征回溯 | `src/seafood_recall_mesh/oxygen_fulfill/contracts.py` `src/seafood_recall_mesh/oxygen_fulfill/tank_engine.py` `src/seafood_recall_mesh/oxygen_fulfill/service.py` | `tests/test_oxygen_fulfill.py` |
| M6 | 位置去偏重排与版本缓存 (`debiased_fusion`) | 截断 IPS 曝光位置倾向去偏重排、全拦截/零命中防除零安全状态码与策略/库存版本缓存失效 | `src/seafood_recall_mesh/debiased_fusion/contracts.py` `src/seafood_recall_mesh/debiased_fusion/reranker.py` `src/seafood_recall_mesh/debiased_fusion/service.py` | `tests/test_debiased_fusion.py` |
| M7 | 多跳归因与履约审计单 (`harbor_evidence`) | 多跳候选漏斗折损统计、禁渔/缺氧拦截原因码清单与 SHA-256 可复核审计单持久化、冷链折损记录落库与既有审计入口回读 | `src/seafood_recall_mesh/harbor_evidence/contracts.py` `src/seafood_recall_mesh/harbor_evidence/auditor.py` `src/seafood_recall_mesh/harbor_evidence/service.py` | `tests/test_harbor_evidence.py` `tests/test_margin_adjudication.py` |
| M8 | 三余量裁决排位与冷链折损预测 (`margin_adjudication`) | 耐受时长/溶氧/配送半径三余量单调归一化、瓶颈混合安全分、有界精排分裁决（反远港爆品失真）、风险分级与 PIT 折损放大预测；`margin_ranking` 为别名包，`debiased_fusion/margin_adjudicator.py` 为兼容门面 | `src/seafood_recall_mesh/margin_adjudication/contracts.py` `src/seafood_recall_mesh/margin_adjudication/adjudicator.py` `src/seafood_recall_mesh/margin_adjudication/service.py` | `tests/test_margin_adjudication.py` |

## 陷阱登记

| 编号 | 陷阱说明 | 处理位置 | 测试 |
| --- | --- | --- | --- |
| TRAP-19 | 多条海域禁渔/限捕规格/养殖豁免规则同时命中同一货批，按显式优先级与保守拦截规则仲裁，打乱规则顺序结果严格不变 | `src/seafood_recall_mesh/moratorium_fence/fence_engine.py` | `tests/test_moratorium_fence.py::TestMoratoriumFence::test_trap19_priority_adjudication_order_independent` |
| TRAP-23 | 禁渔期半开时间窗 `[start_at, end_at)` 边界精确判定，休渔首秒生效、开渔首秒 `end_at` 立即放行不误杀 | `src/seafood_recall_mesh/moratorium_fence/fence_engine.py` | `tests/test_moratorium_fence.py::TestMoratoriumFence::test_trap23_half_open_window_opening_second_released` |
| TRAP-25 | 多版本及跨通告禁渔生效时间窗重叠检测与冲突分类标记，首尾相接半开区间不误报 | `src/seafood_recall_mesh/moratorium_fence/fence_engine.py` | `tests/test_moratorium_fence.py::TestMoratoriumFence::test_trap25_overlapping_window_detection_and_adjacent_non_overlap` |
| TRAP-31 | 极端分数（`+/-1e300`、`NaN`、`+/-Inf`）输入下平移不变 LogSumExp 与 Softmax 数值稳定、无溢出且概率和为 1 | `src/seafood_recall_mesh/score_calibrator/calibrator.py` | `tests/test_score_calibrator.py::TestScoreCalibrator::test_trap31_extreme_scores_softmax_and_logsumexp` |
| TRAP-42 | 历史成活率与点击率特征按请求时刻 `event_epoch <= as_of_epoch` 严格 Point-in-Time 回溯，修改未来日志绝不改变当前特征 | `src/seafood_recall_mesh/oxygen_fulfill/tank_engine.py` `src/seafood_recall_mesh/core/harbor_store.py` | `tests/test_oxygen_fulfill.py::TestOxygenFulfill::test_trap42_pit_features_immune_to_future_log_mutations` |
| TRAP-43 | 全禁渔拦截、零候选匹配及空相关集评测指标严防 `0/0` 异常并返回显式业务状态码与指标状态 | `src/seafood_recall_mesh/debiased_fusion/reranker.py` | `tests/test_debiased_fusion.py::TestDebiasedFusion::test_trap43_all_moratorium_blocked_returns_explicit_status_code` |
| TRAP-50 | BM25F 词法分与属性余弦分异构尺度经 RRF/分位数校准融合（放大单路常数倍排序不变）并叠加截断 IPS 缓解首屏位置偏差 | `src/seafood_recall_mesh/score_calibrator/calibrator.py` `src/seafood_recall_mesh/debiased_fusion/reranker.py` | `tests/test_score_calibrator.py::TestScoreCalibrator::test_trap50_scale_invariance_bm25_and_cosine` `tests/test_debiased_fusion.py::TestDebiasedFusion::test_trap50_ips_debiasing_promotes_low_slot_lot_over_top_slot_bias` |
| TRAP-54 | 禁渔通告升级或码头活水池库存/溶氧变更触发 SQLite 版本摘要刷新，自动拒绝陈旧召回缓存并重算 | `src/seafood_recall_mesh/core/harbor_store.py` `src/seafood_recall_mesh/debiased_fusion/service.py` | `tests/test_debiased_fusion.py::TestDebiasedFusion::test_trap54_cache_invalidated_after_moratorium_version_update` |
| TRAP-61 | 准入线只做硬过滤、精排看不见余量：逼近红线的远港爆品凭高 merit 分居首；朴素近港加权又会抹平远港爆品成交价值。M8 用三余量归一化安全分 × 有界系数 `[score_floor,1]` 裁决，红线批次被降级而余量充沛的远港爆品顺序不变，且全程无请求级人工开关 | `src/seafood_recall_mesh/margin_adjudication/adjudicator.py` `src/seafood_recall_mesh/debiased_fusion/reranker.py` | `tests/test_margin_adjudication.py::TestMarginAdjudicatorPure::test_redline_far_hit_demoted_below_high_margin_near_lot` `tests/test_margin_adjudication.py::TestMarginAdjudicatorPure::test_healthy_far_hit_keeps_leader_rank_without_distortion` |
| TRAP-62 | 码头余量特征（溶氧等）一变，旧榜必须失效并按同一批 lot 的新余量改判，恢复后可回改；缓存键绑定 `stock_digest`，`CACHE_INVALIDATED_VERSION_CHANGE` 后整条流水线重算，裁决顺序与折损预测随余量变化且确定性可复现 | `src/seafood_recall_mesh/core/harbor_store.py` `src/seafood_recall_mesh/debiased_fusion/reranker.py` | `tests/test_margin_adjudication.py::TestMarginAdjudicationEndToEnd::test_dock_margin_change_invalidates_old_board_and_readjudicates_same_batches` `tests/test_margin_adjudication.py::TestMarginAdjudicationEndToEnd::test_cli_margin_demo_subcommand_reports_full_loop` |
| TRAP-63 | 每次冷链折损必须写入带 SHA-256 的可取回审计单，并经既有 `audit` CLI / `GET /api/audit/{id}` 回读与榜单同批的结果；折损字段纳入校验体，篡改任一折损数值即验签失败；旧审计单在后续改判后仍原样可读 | `src/seafood_recall_mesh/harbor_evidence/auditor.py` `src/seafood_recall_mesh/core/harbor_store.py` `src/seafood_recall_mesh/server.py` | `tests/test_margin_adjudication.py::TestMarginAdjudicationEndToEnd::test_cold_chain_losses_persisted_in_receipt_and_read_back_via_existing_entries` `tests/test_margin_adjudication.py::TestMarginAdjudicationEndToEnd::test_cli_audit_entry_reads_back_same_batch_losses` |

## 架构约束与依赖拓扑

- 模块间依赖构成严格有向无环图（DAG）：`catch_query` → `dual_retriever` → `score_calibrator`；`moratorium_fence` → `oxygen_fulfill` → `margin_adjudication` → `debiased_fusion` → `harbor_evidence`。
- 跨模块交互仅通过各子包公开门面（`__init__.py`、`contracts.py`、`service.py`），无任何跨包私有算法文件穿透；`margin_ranking` 是 M8 的别名包，`debiased_fusion/margin_adjudicator.py` 是兼容再导出门面，规范实现唯一位于 `margin_adjudication/`。
- 状态持久化集中于 `src/seafood_recall_mesh/core/harbor_store.py`（SQLite WAL 模式），每次发布禁渔通告或变更充氧池库存都会原子递增版本号并更新 SHA-256 摘要，驱动下游缓存失效与审计单版本追踪；冷链折损记录同时写入审计单 JSON（纳入校验）与 `cold_chain_loss_records` 表。
