"""兼容门面：余量裁决引擎的规范实现位于 ``margin_adjudication`` 子包。

部分调用方按 M6 重排引擎内部组件的路径引用余量裁决器，本模块原样再导出，
保证 ``from seafood_recall_mesh.debiased_fusion.margin_adjudicator import ...``
与规范包 API 完全一致。
"""

from seafood_recall_mesh.margin_adjudication.adjudicator import (
    DEFAULT_MARGIN_CONFIG,
    MARGIN_ADJUDICATOR_VERSION,
    MarginAdjudicator,
    adjudicate_margins,
    build_margin_dimensions,
    risk_level_for_score,
    smooth_margin_component,
)
from seafood_recall_mesh.margin_adjudication.contracts import (
    ColdChainLossProjection,
    MarginAdjudicationInput,
    MarginAdjudicationReport,
    MarginDimensions,
    MarginProfile,
)

__all__ = [
    "DEFAULT_MARGIN_CONFIG",
    "MARGIN_ADJUDICATOR_VERSION",
    "ColdChainLossProjection",
    "MarginAdjudicationInput",
    "MarginAdjudicationReport",
    "MarginAdjudicator",
    "MarginDimensions",
    "MarginProfile",
    "adjudicate_margins",
    "build_margin_dimensions",
    "risk_level_for_score",
    "smooth_margin_component",
]
