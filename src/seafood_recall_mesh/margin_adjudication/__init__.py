"""M8 余量裁决排位模块：按耐受时长余量、溶氧余量与配送半径余量自动裁决精排名次。

公开门面与契约：

- :class:`MarginAdjudicator`：纯确定性裁决引擎（三余量归一化 + 有界精排分修正 + 折损预测）；
- :class:`MarginAdjudicationService`：带策略配置的服务门面；
- :class:`MarginProfile` / :class:`MarginDimensions`：单批余量画像；
- :class:`ColdChainLossProjection`：写入审计单的冷链折损预测；
- :class:`MarginAdjudicationReport`：整批有序裁决报告。

该模块不持有状态、不依赖任何人工开关；码头余量特征经 ``oxygen_fulfill`` 裁决与
``HarborStore`` 版本摘要进入流水线，特征变更后旧缓存失效并按同批余量重新改判。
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
    LOSS_KIND_PROJECTED,
    RISK_ADEQUATE,
    RISK_COMFORTABLE,
    RISK_CRITICAL,
    RISK_ORDER,
    RISK_TIGHT,
    ColdChainLossProjection,
    MarginAdjudicationInput,
    MarginAdjudicationReport,
    MarginDimensions,
    MarginProfile,
)
from seafood_recall_mesh.margin_adjudication.service import MarginAdjudicationService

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
    "adjudicate_margins",
    "build_margin_dimensions",
    "risk_level_for_score",
    "smooth_margin_component",
]
