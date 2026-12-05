"""M8 余量裁决排位的别名包（``margin_ranking``）。

规范实现位于 :mod:`seafood_recall_mesh.margin_adjudication`；本包仅提供同名
再导出与更贴近“余量排位”语义的别名，便于按领域词汇直接引用。
"""

from seafood_recall_mesh.margin_adjudication import (
    DEFAULT_MARGIN_CONFIG,
    LOSS_KIND_PROJECTED,
    MARGIN_ADJUDICATOR_VERSION,
    RISK_ADEQUATE,
    RISK_COMFORTABLE,
    RISK_CRITICAL,
    RISK_ORDER,
    RISK_TIGHT,
    ColdChainLossProjection,
    MarginAdjudicationInput,
    MarginAdjudicationReport,
    MarginAdjudicationService,
    MarginAdjudicator,
    MarginDimensions,
    MarginProfile,
    adjudicate_margins,
    build_margin_dimensions,
    risk_level_for_score,
    smooth_margin_component,
)

# 领域语义别名：按三类余量裁决排位的引擎
MarginRankingAdjudicator = MarginAdjudicator
MarginRankingService = MarginAdjudicationService
MarginRankingProfile = MarginProfile


def adjudicate_by_margins(items, policy_config=None):
    """函数式便捷入口：构造裁决器并对候选执行余量裁决。"""
    if policy_config is None:
        return adjudicate_margins(items)
    return MarginAdjudicator(
        (policy_config or {}).get("margin_adjudication", {})
        if isinstance(policy_config, dict)
        else None
    ).adjudicate(items)


__all__ = [
    "DEFAULT_MARGIN_CONFIG",
    "LOSS_KIND_PROJECTED",
    "MARGIN_ADJUDICATOR_VERSION",
    "RISK_ADEQUATE",
    "RISK_COMFORTABLE",
    "RISK_CRITICAL",
    "RISK_ORDER",
    "RISK_TIGHT",
    "ColdChainLossProjection",
    "MarginAdjudicationInput",
    "MarginAdjudicationReport",
    "MarginAdjudicationService",
    "MarginAdjudicator",
    "MarginDimensions",
    "MarginProfile",
    "MarginRankingAdjudicator",
    "MarginRankingProfile",
    "MarginRankingService",
    "adjudicate_by_margins",
    "adjudicate_margins",
    "build_margin_dimensions",
    "risk_level_for_score",
    "smooth_margin_component",
]
