"""冷热双库（领域专家智能体知识治理）。

模块划分：
- boundary     工况边界结构化解析、单位归一化与读前硬过滤
- source_dedup 根域名归并 + 内容指纹聚类 + 信源权威加权
- cards        知识卡片数据模型（pydantic）
- store        卡片元数据 SQLite（WAL，旁路失败不阻断）
- dual_store   读写路径：三级准入漏斗 + 工况过滤 + 降权衰减混合检索 + 晋升
- writeback    旁路异步回写器（有界线程池，judge 终局派发）
- governance   生命周期治理：晋升扫描 / 冲突裁决 / TTL 淘汰
"""

from .boundary import (
    BoundaryCheckResult,
    NormalizedBoundary,
    check_boundary_compatibility,
    extract_query_conditions,
    parse_boundary_condition,
)
from .cards import (
    STATUS_CONFLICT_PENDING,
    STATUS_DISCARDED,
    STATUS_EXPIRED,
    STATUS_PROMOTED,
    STATUS_STAGING,
    STATUS_SUPERSEDED,
    TIER_GOLDEN,
    TIER_STAGING,
    BoundaryCondition,
    CardExtractionError,
    CitationSource,
    KnowledgeCard,
    make_card_id,
    render_card_text,
)
from .dual_store import DualKnowledgeStore, get_dual_store
from .source_dedup import (
    SourceIndependenceResult,
    classify_source_tier,
    evaluate_independent_sources,
    snippet_similarity,
)
from .store import KnowledgeCardStore, get_card_store

__all__ = [
    "STATUS_STAGING", "STATUS_PROMOTED", "STATUS_CONFLICT_PENDING",
    "STATUS_EXPIRED", "STATUS_DISCARDED", "STATUS_SUPERSEDED",
    "TIER_GOLDEN", "TIER_STAGING",
    "BoundaryCondition", "CitationSource", "KnowledgeCard",
    "CardExtractionError", "make_card_id", "render_card_text",
    "BoundaryCheckResult", "NormalizedBoundary",
    "check_boundary_compatibility", "extract_query_conditions", "parse_boundary_condition",
    "SourceIndependenceResult", "classify_source_tier",
    "evaluate_independent_sources", "snippet_similarity",
    "KnowledgeCardStore", "get_card_store",
    "DualKnowledgeStore", "get_dual_store",
]
