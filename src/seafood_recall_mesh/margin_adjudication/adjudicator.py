"""余量裁决引擎：三余量单调归一化、瓶颈安全分、有界精排分裁决与冷链折损预测。

设计原则（对应业务约束）：

1. **余量是排位信号而不是第二套准入开关**：M5 硬门禁已剔除越线货批，本引擎对所有
   通过门禁的货批一视同仁地按余量改判，流水线中不存在任何请求级人工开关。
2. **不抹平远港爆品的成交价值**：裁决分 = 精排 merit 分 × 有界安全系数
   ``[score_floor, 1]``。余量充沛时系数趋近 1，远港高相关爆品维持原排位；只有逼近
   红线（任一余量趋零）的货批才会被实质性降级，避免“近港高余量一律加权”造成的排位失真。
3. **顺序确定性**：所有函数纯函数、无随机、无时钟；同分按 ``lot_id`` 字典序收敛。
4. **特征变更即改判**：输入余量来自当前码头快照与当前请求几何；库存摘要变更驱动上层
   缓存失效后，本引擎对同一批 lot 重新计算，榜单随之改判。
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Sequence

from seafood_recall_mesh.margin_adjudication.contracts import (
    ColdChainLossProjection,
    MarginAdjudicationInput,
    MarginAdjudicationReport,
    MarginDimensions,
    MarginProfile,
    RISK_ADEQUATE,
    RISK_COMFORTABLE,
    RISK_CRITICAL,
    RISK_TIGHT,
)

MARGIN_ADJUDICATOR_VERSION = "margin-adjudication-v1"

DEFAULT_MARGIN_CONFIG: dict[str, float] = {
    # 半饱和参考余量：余量等于参考值时该维度安全分量为 0.5
    "duration_ref_hours": 4.0,
    "oxygen_ref_mg_l": 1.0,
    "radius_ref_km": 120.0,
    # 三维综合权重（内部会归一化）
    "duration_weight": 0.34,
    "oxygen_weight": 0.36,
    "radius_weight": 0.30,
    # 瓶颈分量在综合余量分中的混合比例：越接近红线的维度越有否决式影响
    "bottleneck_blend": 0.35,
    # 红线货批保留的精排分下限系数，保证余量裁决是“有界修正”而非重写相关性
    "score_floor": 0.35,
    # 薄余量对 PIT 历史折损率的最大放大系数
    "loss_margin_penalty": 0.25,
    "loss_rate_clip": 0.95,
}


def _finite_float(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def smooth_margin_component(margin: float, reference: float) -> float:
    """将物理余量单调映射到 ``[0, 1]``：``m / (m + ref)``。

    零余量（恰好压在准入红线上）-> 0；余量越大越趋近 1；负余量防御性截断为 0。
    映射对常数尺度保持单调且不会因量纲不同而失真。
    """
    m = _finite_float(margin, 0.0)
    ref = _finite_float(reference, DEFAULT_MARGIN_CONFIG["duration_ref_hours"])
    ref = max(1e-9, ref)
    if m < 0.0:
        m = 0.0
    return max(0.0, min(1.0, m / (m + ref)))


def risk_level_for_score(margin_score: float) -> str:
    """按综合余量安全分划分四级风险（仅用于审计与告警，不参与硬过滤）。"""
    score = _finite_float(margin_score, 0.0)
    if score >= 0.75:
        return RISK_COMFORTABLE
    if score >= 0.55:
        return RISK_ADEQUATE
    if score >= 0.35:
        return RISK_TIGHT
    return RISK_CRITICAL


def build_margin_dimensions(
    *,
    tolerance_margin_hours: float,
    oxygen_margin_mg_l: float,
    radius_margin_km: float,
    estimated_transit_hours: float = 0.0,
    endurance_hours: float = 0.0,
    oxygen_mg_l: float = 0.0,
    min_oxygen_mg_l: float = 0.0,
    distance_km: float = 0.0,
    effective_radius_km: float = 0.0,
) -> MarginDimensions:
    """从 M5 履约裁决字段构造三余量画像（缺失量按 0 兜底，绝不抛异常）。"""
    return MarginDimensions(
        tolerance_margin_hours=_finite_float(tolerance_margin_hours),
        oxygen_margin_mg_l=_finite_float(oxygen_margin_mg_l),
        radius_margin_km=_finite_float(radius_margin_km),
        estimated_transit_hours=_finite_float(estimated_transit_hours),
        endurance_hours=_finite_float(endurance_hours),
        oxygen_mg_l=_finite_float(oxygen_mg_l),
        min_oxygen_mg_l=_finite_float(min_oxygen_mg_l),
        distance_km=_finite_float(distance_km),
        effective_radius_km=_finite_float(effective_radius_km),
    )


class MarginAdjudicator:
    """按三余量对精排候选做确定性有界裁决的纯算法引擎。"""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        conf = dict(DEFAULT_MARGIN_CONFIG)
        if cfg:
            for key, value in cfg.items():
                if key in DEFAULT_MARGIN_CONFIG and value is not None:
                    conf[key] = _finite_float(value, DEFAULT_MARGIN_CONFIG[key])
        self.duration_ref_hours = max(1e-6, conf["duration_ref_hours"])
        self.oxygen_ref_mg_l = max(1e-6, conf["oxygen_ref_mg_l"])
        self.radius_ref_km = max(1e-6, conf["radius_ref_km"])

        w_t = max(0.0, conf["duration_weight"])
        w_o = max(0.0, conf["oxygen_weight"])
        w_r = max(0.0, conf["radius_weight"])
        w_sum = w_t + w_o + w_r
        if w_sum <= 0.0:
            w_t, w_o, w_r = 0.34, 0.36, 0.30
            w_sum = 1.0
        self.duration_weight = w_t / w_sum
        self.oxygen_weight = w_o / w_sum
        self.radius_weight = w_r / w_sum

        self.bottleneck_blend = max(0.0, min(1.0, conf["bottleneck_blend"]))
        self.score_floor = max(0.0, min(1.0, conf["score_floor"]))
        self.loss_margin_penalty = max(0.0, conf["loss_margin_penalty"])
        self.loss_rate_clip = max(0.0, min(1.0, conf["loss_rate_clip"]))
        self.config_fingerprint = self._compute_config_fingerprint()

    def _compute_config_fingerprint(self) -> str:
        payload = {
            "duration_ref_hours": round(self.duration_ref_hours, 6),
            "oxygen_ref_mg_l": round(self.oxygen_ref_mg_l, 6),
            "radius_ref_km": round(self.radius_ref_km, 6),
            "duration_weight": round(self.duration_weight, 6),
            "oxygen_weight": round(self.oxygen_weight, 6),
            "radius_weight": round(self.radius_weight, 6),
            "bottleneck_blend": round(self.bottleneck_blend, 6),
            "score_floor": round(self.score_floor, 6),
            "loss_margin_penalty": round(self.loss_margin_penalty, 6),
            "loss_rate_clip": round(self.loss_rate_clip, 6),
            "version": MARGIN_ADJUDICATOR_VERSION,
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def component_scores(self, dims: MarginDimensions) -> tuple[float, float, float]:
        """返回耐受时长、溶氧、配送半径三维归一化安全分量。"""
        c_t = smooth_margin_component(dims.tolerance_margin_hours, self.duration_ref_hours)
        c_o = smooth_margin_component(dims.oxygen_margin_mg_l, self.oxygen_ref_mg_l)
        c_r = smooth_margin_component(dims.radius_margin_km, self.radius_ref_km)
        return c_t, c_o, c_r

    def margin_score(self, dims: MarginDimensions) -> tuple[float, float, float, float]:
        """返回 (综合余量分, 瓶颈分, 加权均值, 三维分量)。"""
        c_t, c_o, c_r = self.component_scores(dims)
        weighted = (
            self.duration_weight * c_t
            + self.oxygen_weight * c_o
            + self.radius_weight * c_r
        )
        bottleneck = min(c_t, c_o, c_r)
        blend = self.bottleneck_blend
        score = (1.0 - blend) * weighted + blend * bottleneck
        return max(0.0, min(1.0, score)), bottleneck, weighted, (c_t, c_o, c_r)

    def safety_factor_for(self, margin_score: float) -> float:
        """有界系数：余量满分 -> 1；零余量 -> ``score_floor``。"""
        m = max(0.0, min(1.0, _finite_float(margin_score)))
        return self.score_floor + (1.0 - self.score_floor) * m

    def build_profile(
        self,
        lot_id: str,
        base_score: float,
        dimensions: MarginDimensions,
    ) -> MarginProfile:
        """对单个货批生成余量画像与裁决分。"""
        base = max(0.0, min(1.0, _finite_float(base_score)))
        m_score, bottleneck, _weighted, (c_t, c_o, c_r) = self.margin_score(dimensions)
        factor = self.safety_factor_for(m_score)
        adj_score = base * factor
        level = risk_level_for_score(m_score)
        weakest = min(
            (
                ("tolerance_duration", c_t, dimensions.tolerance_margin_hours, "h"),
                ("dissolved_oxygen", c_o, dimensions.oxygen_margin_mg_l, "mg/L"),
                ("delivery_radius", c_r, dimensions.radius_margin_km, "km"),
            ),
            key=lambda item: (item[1], item[0]),
        )
        reason = (
            f"MARGIN_ADJUDICATED:{level}:weakest={weakest[0]}:"
            f"margin={weakest[2]:.3f}{weakest[3]}:factor={factor:.3f}"
        )
        return MarginProfile(
            lot_id=str(lot_id),
            dimensions=dimensions,
            tolerance_component=c_t,
            oxygen_component=c_o,
            radius_component=c_r,
            margin_score=m_score,
            bottleneck_score=bottleneck,
            safety_factor=factor,
            risk_level=level,
            base_score=base,
            adjudication_score=adj_score,
            adjudication_reason=reason,
        )

    def adjudicate(
        self,
        items: Sequence[MarginAdjudicationInput | tuple[str, float, MarginDimensions]],
    ) -> MarginAdjudicationReport:
        """对一批候选执行余量裁决并按裁决分降序、lot_id 升序确定性排序。"""
        profiles: list[MarginProfile] = []
        for item in items:
            if isinstance(item, MarginAdjudicationInput):
                dims = build_margin_dimensions(
                    tolerance_margin_hours=item.tolerance_margin_hours,
                    oxygen_margin_mg_l=item.oxygen_margin_mg_l,
                    radius_margin_km=item.radius_margin_km,
                )
                profiles.append(self.build_profile(item.lot_id, item.base_score, dims))
            else:
                lot_id, base_score, dims = item
                profiles.append(self.build_profile(lot_id, base_score, dims))
        profiles.sort(key=lambda p: (-p.adjudication_score, -p.base_score, p.lot_id))
        return MarginAdjudicationReport(
            profiles=tuple(profiles),
            weights={
                "tolerance_duration": round(self.duration_weight, 6),
                "dissolved_oxygen": round(self.oxygen_weight, 6),
                "delivery_radius": round(self.radius_weight, 6),
            },
            reference_scales={
                "duration_ref_hours": self.duration_ref_hours,
                "oxygen_ref_mg_l": self.oxygen_ref_mg_l,
                "radius_ref_km": self.radius_ref_km,
            },
            score_floor=self.score_floor,
            config_fingerprint=self.config_fingerprint,
        )

    def project_cold_chain_loss(
        self,
        *,
        lot_id: str,
        planned_kg: float,
        available_kg: float,
        pit_transit_loss_rate: float,
        profile: MarginProfile,
    ) -> ColdChainLossProjection:
        """基于 PIT 历史运输折损率与当前余量风险预测本批冷链折损。

        薄余量按 ``loss_margin_penalty * (1 - margin_score)`` 放大历史折损率，
        使“临近红线”的批次在审计单中体现更高的预期损耗；余量充沛时预测率回归
        经验折损率，不因裁决权重而虚增损耗。
        """
        pit_rate = max(0.0, min(1.0, _finite_float(pit_transit_loss_rate)))
        planned = max(0.0, _finite_float(planned_kg))
        available = max(0.0, _finite_float(available_kg))
        risk_multiplier = 1.0 + self.loss_margin_penalty * (1.0 - profile.margin_score)
        projected_rate = min(
            self.loss_rate_clip,
            max(0.0, pit_rate * risk_multiplier),
        )
        loss_kg = planned * projected_rate
        dims = profile.dimensions
        return ColdChainLossProjection(
            lot_id=str(lot_id),
            planned_kg=planned,
            available_kg=available,
            pit_transit_loss_rate=pit_rate,
            margin_risk_multiplier=risk_multiplier,
            projected_loss_rate=projected_rate,
            estimated_loss_kg=loss_kg,
            margin_score=profile.margin_score,
            risk_level=profile.risk_level,
            tolerance_margin_hours=dims.tolerance_margin_hours,
            oxygen_margin_mg_l=dims.oxygen_margin_mg_l,
            radius_margin_km=dims.radius_margin_km,
        )


def adjudicate_margins(
    items: Sequence[MarginAdjudicationInput | tuple[str, float, MarginDimensions]],
    config: dict[str, Any] | None = None,
) -> MarginAdjudicationReport:
    """函数式便捷入口：用给定策略配置构造裁决器并对候选批次执行三余量裁决。"""
    return MarginAdjudicator(config).adjudicate(items)
