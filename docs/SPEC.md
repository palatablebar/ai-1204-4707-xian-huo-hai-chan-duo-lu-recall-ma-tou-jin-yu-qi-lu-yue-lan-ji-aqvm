# 契约规范与数据字典 (`SPEC.md`)

## 1. 业务链路与跨模块版本传播

买家鲜活海产检索请求按固定顺序流经 8 个业务子包（`margin_ranking` 为 M8 的别名包）：

1. `catch_query`：完成俗名归一（如「大黄花」→「大黄鱼」、「红膏蟹」→「三疣梭子蟹」、「花龙」→「锦绣龙虾」）、克重规格抽取、海域映射、8 维冷链属性意图向量构造与履约时点 `as_of_ts` 锁定。
2. `dual_retriever`：执行多字段加权 BM25F 词法检索与 8 维冷链活鲜属性余弦向量召回，保留原始异构尺度分数。
3. `score_calibrator`：通过 RRF + 经验分位数实现正倍缩放不变融合，并使用平移不变 LogSumExp 与 Softmax 生成有限归一化概率。
4. `moratorium_fence`：读取 SQLite 活跃禁渔通告，按 `[start_epoch, end_epoch)` 半开时间窗过滤，并用显式优先级全序键 `(-priority, action_severity, -version, order_id)` 完成规则顺序无关裁决，同时输出重叠窗口冲突清单。
5. `oxygen_fulfill`：读取码头活水充氧池实时快照，校验池状态、溶氧量、最小起订库存与 Haversine 冷链配送半径/续航时长；按 `event_epoch <= as_of_epoch` 严格回溯历史成活率与曝光日志；并在裁决结论 `LotFulfillmentVerdict` 上显式输出三类余量原始量 `tolerance_margin_hours`、`oxygen_margin_mg_l`、`radius_margin_km`。
6. `debiased_fusion`：基于 PIT 曝光样本计算截断 IPS 去偏点击率（$p_k = 1 / (1 + \eta \ln k)$），融合校准召回分与 PIT 成活率得到精排 merit 分，随后调用 `margin_adjudication` 按耐受时长余量、溶氧余量与配送半径余量对通过硬门禁的货批执行有界裁决重排；查询/写入绑定 `(query_fingerprint, as_of_ts, policy_digest, stock_digest)` 的版本化缓存；对空候选或空相关集返回显式状态码。
7. `harbor_evidence`：汇总各跳候选折损数量、禁渔与充氧拦截原因码统计，生成带 SHA-256 校验码的 `HarborAuditReceipt`（`cold_chain_losses` 字段含与榜单同批的冷链折损记录）并落库。
8. `margin_adjudication`（M8 余量裁决）：纯确定性引擎，流水线始终启用且无请求级人工开关。三维余量经半饱和单调映射 `c = m / (m + ref)` 归一化，按策略权重加权并混入瓶颈分量得到 `margin_score ∈ [0,1]`；裁决分 `adjudication_score = merit_score × (score_floor + (1 - score_floor) × margin_score)`（默认 `score_floor=0.35`）：余量充沛时系数趋近 1，远港高相关爆品排位不失真；逼近红线（任一余量趋零）时被实质性降级。风险分级为 `COMFORTABLE / ADEQUATE / TIGHT / CRITICAL`。冷链折损预测以 PIT 历史运输折损率为基底，按 `projected_loss_rate = pit_loss_rate × (1 + loss_margin_penalty × (1 - margin_score))`（上限 `loss_rate_clip`）计算，并给出 `estimated_loss_kg = planned_kg × projected_loss_rate`。

当任一入口调用 `moratorium_fence.publish_order` 或 `oxygen_fulfill.update_tank_stock` 时，`HarborStore` 原子刷新 `policy_digest` 或 `stock_digest`，并将不匹配当前摘要的 `recall_cache` 记录标记为陈旧，后续检索自动触发 `CACHE_INVALIDATED_VERSION_CHANGE` 并基于最新状态重算。

## 2. SQLite WAL 数据表字典

| 表名 | 主键 | 核心字段 | 用途 |
| --- | --- | --- | --- |
| `moratorium_orders` | `(order_id, version)` | `sea_zone`, `species_scope_json`, `origin_scope_json`, `gear_scope_json`, `min_weight_g`, `action`, `reason_code`, `priority`, `start_epoch`, `end_epoch`, `active` | 存储多版本禁渔/限规格/持证豁免通告 |
| `pier_tank_stocks` | `tank_id` (`lot_id` 唯一) | `available_kg`, `oxygen_mg_l`, `water_temp_c`, `tank_status`, `stock_version`, `updated_at` | 存储码头活水充氧池实时库存与溶氧状态 |
| `survival_exposure_logs` | `log_id` | `lot_id`, `event_ts`, `event_epoch`, `position`, `impressions`, `clicks`, `dispatched_kg`, `survived_kg`, `transit_loss_rate` | 存储带时间戳的历史曝光点击与成活率日志，支持 PIT 索引查询 |
| `recall_cache` | `cache_key` | `query_fingerprint`, `as_of_ts`, `policy_digest`, `stock_digest`, `payload_json`, `is_stale` | 存储绑定策略与库存摘要的版本化召回结果缓存 |
| `audit_receipts` | `receipt_id` | `query_id`, `as_of_ts`, `status_code`, `policy_digest`, `stock_digest`, `checksum_sha256`, `receipt_json` | 存储带完整性校验摘要的履约过滤审计单（`receipt_json.cold_chain_losses` 内含同批冷链折损记录与三余量快照） |
| `cold_chain_loss_records` | `loss_record_id` | `receipt_id`, `query_id`, `as_of_ts`, `lot_id`, `final_rank`, `record_kind`, `loss_rate`, `loss_kg`, `planned_kg`, `margin_score`, `risk_level`, `record_json` | 存储每次裁决批次的冷链折损预测单，可按 `receipt_id`/`lot_id` 回读；主回读入口仍是审计单 |
| `mesh_state_meta` | `meta_key` | `meta_value`, `updated_at` | 记录 `policy_revision`、`stock_revision`、`policy_digest`、`stock_digest` |

## 3. 状态码与拦截原因码字典

### 重排安全状态码 (`status_code`)
- `OK`：正常放行至少 1 批合规活鲜货批。
- `DEGRADED_PARTIAL`：请求缺失或格式异常的 `as_of` 时间戳已回退至默认履约时点并完成部分放行。
- `NO_CANDIDATE_MATCH`：双路召回无匹配货批，安全返回空列表。
- `ALL_MORATORIUM_BLOCKED`：全部召回货批被禁渔/限规格/赤潮通告拦截，零可售放行。
- `ALL_FULFILLMENT_REJECTED`：通过禁渔门禁的货批全部因溶氧不足、池过期、库存短缺或超配送半径被过滤。

### 缓存状态码 (`cache_status`)
- `CACHE_HIT`：命中与当前 `policy_digest` 及 `stock_digest` 一致的最新缓存。
- `CACHE_MISS`：首次查询未命中缓存，计算后写入。
- `CACHE_INVALIDATED_VERSION_CHANGE`：检测到同查询旧版本缓存但策略或库存摘要已变更，自动清理并重算。
- `CACHE_BYPASS`：调用方显式关闭缓存读取。

### 禁渔与充氧拦截原因码 (`reason_code`)
- `MORATORIUM_ZONE_BAN`：海域伏季休渔总禁捕令拦截。
- `SIZE_UNDER_LIMIT`：单尾/单只克重低于法定最小可上市规格。
- `RED_TIDE_CLOSURE`：赤潮应急封港最高优先级禁售令。
- `SPECIES_EXTENDED_BAN`：重点品种延后开渔专项禁捕令。
- `PERMIT_EXEMPT_PASS` / `HOOK_GEAR_EXEMPT`：持证网箱养殖或传统钓具豁免放行。
- `OXYGEN_LOW` / `TANK_EXPIRED` / `TANK_DEGRADED` / `STOCK_SHORTAGE` / `OUT_OF_RADIUS` / `ENDURANCE_EXCEEDED`：活水充氧池履约硬约束拒绝码。

### M8 余量裁决风险分级与折损记录字段

- 余量风险等级 `margin_risk_level`（仅用于排位修正、审计与告警，不替代硬门禁）：
  - `COMFORTABLE`：`margin_score >= 0.75`，三余量整体充沛，裁决系数趋近 1；
  - `ADEQUATE`：`0.55 <= margin_score < 0.75`；
  - `TIGHT`：`0.35 <= margin_score < 0.55`，榜单警告 `MARGIN_RISK_TIGHT:<lot_id>`；
  - `CRITICAL`：`margin_score < 0.35`（含任一余量恰好为 0 的红线边界），警告 `MARGIN_RISK_CRITICAL:<lot_id>`。
- 每个重排候选 `rerank_result.ranked[]` 新增：`merit_score`（旧 IPS 精排分）、`final_score`（余量裁决分，即排序键）、`tolerance_margin_hours`、`oxygen_margin_mg_l`、`radius_margin_km`、三维归一化分量、`margin_score`、`margin_safety_factor`、`margin_risk_level`、`adjudication_reason`；`rerank_result.margin_adjudication` 含裁决参数指纹、权重、`legacy_merit_order_lot_ids` 与 `margin_adjudicated_order_lot_ids` 对照及 `order_changed`。
- 审计单 `cold_chain_losses[]` 每条记录含 `loss_record_id`（`CCL-` + SHA-256 前 12 位）、`receipt_id`、`lot_id`、`final_rank`、`planned_kg`、`available_kg`、`pit_transit_loss_rate`、`margin_risk_multiplier`、`projected_loss_rate`（别名 `loss_rate`）、`estimated_loss_kg`（别名 `loss_kg`）、`margin_score`、`risk_level` 与三余量快照；记录集合与 `released_lot_ids` / 榜单同批同序，并纳入审计单 SHA-256 校验。

## 4. HTTP API 与 CLI 接口

- `GET /healthz`：健康检查与当前版本摘要。
- `GET /routes`：列出全部 HTTP 路由清单。
- `GET /api/state/version`：读取最新策略/库存版本号与摘要。
- `GET /api/moratorium/overlaps`：返回全部半开时间窗重叠冲突。
- `POST /api/recall`：执行多路召回与履约拦截流水线（返回的 `rerank_result.ranked` 为三余量裁决后榜单，`audit_receipt.cold_chain_losses` 为同批折损单）。
- `POST /api/moratorium/orders`：发布或升级禁渔通告并触发缓存失效。
- `POST /api/tanks/stock`：更新码头充氧池库存与溶氧余量特征并触发缓存失效（`stock_digest` 变化驱动余量榜单重算）。
- `GET /api/audits` / `GET /api/audit/{receipt_id}`：列出或核验履约审计单（详情含 `cold_chain_losses` 与三余量，`/api/audits` 摘要含 `cold_chain_loss_count`）。
- `GET /api/cold-chain/losses?receipt_id=...&lot_id=...&limit=...`：从 `cold_chain_loss_records` 表按审计单号/货批号回读冷链折损记录。
- CLI 子命令：`demo`、`degraded`、`margin-demo`（三余量裁决—余量变更失效改判—审计回读闭环演示）、`recall`、`update-ban`、`update-stock`、`audit`、`losses`。
