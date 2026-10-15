"""冷热双库的知识卡片数据模型。

为什么不存原始检索文本：外部调研拿到的网页/文献片段含大量冗余铺垫与口语化
表述，直接切片入库会稀释向量精度。回写单元是结构化提炼后的「原子知识卡片」，
工科场景下数值结论必须绑定工况边界条件（温度/压力/介质/标准号），
否则等于把特定工况下的极限参数当成通用常数写进知识库。

字段口径与项目现状的对应关系（代码对账）：
- confidence_score 不来自模型自评。research/state.py 删过启发式打分
  （0.5 + 0.1*证据数 - 0.2*问题数），本模块沿用同一立场：用「证据逐字校验
  通过率」作为置信度，由程序计算，阈值 DUAL_KB_MIN_CONFIDENCE。
- citations 的 snippet 直接用 Evidence.quote（原文逐字摘录），
  published_date 取 Source.publication_year。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from pydantic import BaseModel, Field

from .. import config

# 卡片状态机：STAGING（动态池可召回）→ PROMOTED（已进 Golden KB）；
# CONFLICT_PENDING（冲突熔断，暂停召回，等人工裁决）；EXPIRED（归档淘汰）。
STATUS_STAGING = "STAGING"
STATUS_PROMOTED = "PROMOTED"
STATUS_CONFLICT_PENDING = "CONFLICT_PENDING"
STATUS_EXPIRED = "EXPIRED"
STATUS_DISCARDED = "DISCARDED"   # 人工裁决：丢弃

TIER_GOLDEN = "TIER_1_GOLDEN"
TIER_STAGING = "TIER_2_STAGING"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CardExtractionError(Exception):
    """卡片结构化提炼失败（LLM 降级 / JSON 解析失败 / 必填字段缺失）。"""


class CitationSource(BaseModel):
    """一条独立信源。domain 用于独立信源去重（同一文章的转载只算 1 个）。"""

    source_id: str = Field(default="", description="来源ID或规范化URL")
    domain: str = Field(default="", description="独立信源根域名或数据源名称")
    snippet: str = Field(default="", description="支撑结论的原文逐字摘录")
    published_date: Optional[str] = Field(default=None, description="文献或标准发布日期")


class BoundaryCondition(BaseModel):
    """结论成立的工程前提。工科场景必填，缺失即拒绝入库。"""

    parameter: str = Field(description="工况参数名，如'工作温度'、'遵循标准'")
    value_range: str = Field(description="适用范围，如'150°C ~ 300°C'、'GB/T 150.3-2024'")


class KnowledgeCard(BaseModel):
    """原子知识卡片：一次结构化提炼的最小回写单元。"""

    card_id: str = Field(default="", description="基于标准化问题生成的唯一哈希ID")
    standardized_query: str = Field(description="消岐并标准化后的工程子问题（用于向量化检索）")
    domain_tags: List[str] = Field(default_factory=list, description="领域分类标签")
    atomic_conclusion: str = Field(description="提炼后的无歧义工程结论陈述")
    boundary_conditions: List[BoundaryCondition] = Field(
        default_factory=list, description="该结论成立的工程前提与边界条件（工科必填）")
    citations: List[CitationSource] = Field(default_factory=list, description="独立信源列表")

    # 准入与治理元数据
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    independent_source_count: int = Field(default=0)
    status: str = Field(default=STATUS_STAGING)
    hit_count: int = Field(default=0)
    negative_feedback: int = Field(default=0)
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: Optional[datetime] = None
    promoted_at: Optional[datetime] = None
    promoted_by: str = ""
    # 溯源：产出该卡片的调研 run 与 claim
    origin_run_id: str = ""
    origin_claim_id: str = ""

    def model_post_init(self, __ctx: object) -> None:
        if not self.expires_at:
            self.expires_at = self.created_at + timedelta(days=config.DUAL_KB_TTL_DAYS)
        if not self.independent_source_count:
            self.independent_source_count = len(independent_domains(self.citations))


def independent_domains(citations: List[CitationSource]) -> set:
    """独立信源去重：按 domain 归并，同一根域名/数据源只算 1 个。"""
    return {c.domain.strip().lower() for c in citations if c.domain.strip()}


def make_card_id(standardized_query: str) -> str:
    """card_id 由标准化问题哈希得到：同一个子问题重复回写收敛到同一张卡。"""
    return hashlib.md5(standardized_query.strip().encode("utf-8")).hexdigest()[:12]


def render_card_text(card: KnowledgeCard) -> str:
    """卡片入库文本：问题 + 适用工况 + 结论。工况必须显式出现在文本里，
    否则检索命中的卡片脱离了边界条件就是危险知识。"""
    boundary = "; ".join(
        f"{b.parameter}={b.value_range}" for b in card.boundary_conditions
    ) or "未标注"
    return (
        f"问题: {card.standardized_query}\n"
        f"适用工况: {boundary}\n"
        f"结论: {card.atomic_conclusion}"
    )


def card_metadata(card: KnowledgeCard) -> dict:
    """Staging 集合的 metadata。数值字段用时间戳存，便于向量库侧按值过滤。"""
    return {
        "card_id": card.card_id,
        "status": card.status,
        "hit_count": card.hit_count,
        "created_at_ts": card.created_at.timestamp(),
        "expires_at_ts": (card.expires_at.timestamp() if card.expires_at else 0.0),
        "domain_tags": ",".join(card.domain_tags),
        "independent_source_count": card.independent_source_count,
        "confidence_score": card.confidence_score,
        "origin_run_id": card.origin_run_id,
    }
