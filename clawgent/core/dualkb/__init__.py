"""冷热双库（领域专家智能体知识治理）。

模块划分：
- cards      知识卡片数据模型（pydantic）
- store      卡片元数据 SQLite（WAL，旁路失败不阻断）
- dual_store 读写路径：三级准入漏斗 + 降权衰减混合检索 + 晋升
- writeback  旁路异步回写器（有界线程池，judge 终局派发）
- governance 生命周期治理：晋升扫描 / 冲突裁决 / TTL 淘汰
"""

from .cards import (
    STATUS_CONFLICT_PENDING,
    STATUS_DISCARDED,
    STATUS_EXPIRED,
    STATUS_PROMOTED,
    STATUS_STAGING,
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
from .store import KnowledgeCardStore, get_card_store

__all__ = [
    "STATUS_STAGING", "STATUS_PROMOTED", "STATUS_CONFLICT_PENDING",
    "STATUS_EXPIRED", "STATUS_DISCARDED",
    "TIER_GOLDEN", "TIER_STAGING",
    "BoundaryCondition", "CitationSource", "KnowledgeCard",
    "CardExtractionError", "make_card_id", "render_card_text",
    "KnowledgeCardStore", "get_card_store",
    "DualKnowledgeStore", "get_dual_store",
]
