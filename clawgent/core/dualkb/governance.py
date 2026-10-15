"""冷热双库的生命周期治理：晋升扫描 / 人工确认 / 冲突裁决 / TTL 淘汰。

对应方案的「高频晋升与生命周期治理」闭环：

- 离线晋升流水线：扫描 Staging 里命中与信源达标的「准金牌卡片」，
  导出结构化 Markdown 审核单（workspace/review/），等人工确认；
- 人工确认后才执行 promote_card：写 Golden KB → 状态置 PROMOTED → 删 Staging。
  没有任何自动晋升路径，Golden KB 的写入全部由人触发；
- 冲突裁决：CONFLICT_PENDING 卡片等人工 keep/discard；
- 冷数据淘汰：到期且命中低于阈值的长尾卡片归档 EXPIRED 并移出向量索引。

本模块所有函数都是普通同步函数，可由 CLI 直接调，也可被定时任务调。
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from .. import config
from ..audit import (
    KNOWLEDGE_CARD_EVICTED,
    STATUS_DEGRADED,
    STATUS_SUCCESS,
    emit,
)
from .cards import (
    STATUS_CONFLICT_PENDING,
    STATUS_DISCARDED,
    STATUS_STAGING,
    BoundaryCondition,
    CitationSource,
    KnowledgeCard,
    render_card_text,
)
from .dual_store import DualKnowledgeStore, get_dual_store
from .store import KnowledgeCardStore, get_card_store


def render_review_markdown(candidates: list[dict]) -> str:
    """晋升审核单：领域工程师逐张确认，确认后执行 promote 命令。"""
    lines = [
        "# 知识卡片晋升审核单",
        "",
        f"- 生成时间: {datetime.now(timezone.utc).isoformat()}",
        f"- 候选数量: {len(candidates)}",
        f"- 准入门槛: 命中 ≥ {config.DUAL_KB_PROMOTE_MIN_HITS} 次，"
        f"独立信源 ≥ {config.DUAL_KB_PROMOTE_MIN_SOURCES} 个，无冲突告警，无点踩",
        "",
        "确认晋升: `python scripts/dual_kb_governance.py promote <card_id> --reviewer <你的名字>`",
        "",
    ]
    for i, c in enumerate(candidates, 1):
        card_id = c.get('card_id', '')
        lines += [
            f"## {i}. {c.get('standardized_query', '')}",
            "",
            f"- 卡片ID: `{card_id}`",
            f"- 结论: {c.get('atomic_conclusion', '')}",
            f"- 命中次数: {c.get('hit_count', 0)} ｜ 独立信源: "
            f"{c.get('independent_source_count', 0)} ｜ 置信度: "
            f"{c.get('confidence_score', 0)}",
            f"- 入库时间: {c.get('created_at', '')} ｜ 到期时间: {c.get('expires_at', '')}",
            f"- 来源调研: run={c.get('origin_run_id', '')} claim={c.get('origin_claim_id', '')}",
            "",
            f"确认晋升: `python scripts/dual_kb_governance.py promote {card_id} "
            f"--reviewer <你的名字>`",
            "",
        ]
    return "\n".join(lines)


def run_promotion_scan(store: KnowledgeCardStore | None = None,
                       export: bool = True) -> dict:
    """扫描准金牌卡片并导出审核单。不晋升任何卡片，只产出待确认清单。"""
    store = store or get_card_store()
    candidates = store.promotion_candidates(
        min_hits=config.DUAL_KB_PROMOTE_MIN_HITS,
        min_sources=config.DUAL_KB_PROMOTE_MIN_SOURCES)
    result = {"candidates": candidates, "review_file": ""}
    if export and candidates:
        os.makedirs(config.DUAL_KB_REVIEW_DIR, exist_ok=True)
        path = os.path.join(
            config.DUAL_KB_REVIEW_DIR,
            f"promotion_review_{datetime.now(timezone.utc).strftime('%Y%m%d')}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(render_review_markdown(candidates))
        result["review_file"] = path
    return result


def run_ttl_eviction(dual: DualKnowledgeStore | None = None) -> dict:
    """淘汰到期且低命中的长尾卡片：SQL 归档 EXPIRED + 向量索引移除。

    高命中（≥ DUAL_KB_EVICT_MAX_HITS）的到期卡片不淘汰 —— 它们大概率是
    晋升候选，交给晋升流水线处理。
    """
    dual = dual or get_dual_store()
    expired = dual.cards.expired_low_hit_cards(config.DUAL_KB_EVICT_MAX_HITS)
    evicted: list[str] = []
    for card in expired:
        card_id = card.get("card_id", "")
        try:
            dual.staging.delete_card(card_id)
        except Exception as e:
            print(f"[DualKB] 向量移除失败（继续归档）: {card_id}: {e}")
        dual.cards.mark_expired(card_id)
        evicted.append(card_id)
        emit(KNOWLEDGE_CARD_EVICTED, status=STATUS_SUCCESS, metadata={
            "card_id": card_id, "hit_count": card.get("hit_count", 0),
            "expires_at": card.get("expires_at", "")})
    return {"evicted": evicted, "count": len(evicted)}


def resolve_conflict(conflict_id: int, keep: bool, note: str,
                     dual: DualKnowledgeStore | None = None) -> dict:
    """人工裁决冲突。

    keep=True：存量卡片恢复 STAGING（向量侧状态同步改回）；
    keep=False：存量卡片标记 DISCARDED 并移出向量索引。
    触发冲突的新卡片无论如何都不写入 —— 冲突未裁决前不放行任何一侧。
    """
    dual = dual or get_dual_store()
    ok = dual.cards.resolve_conflict(conflict_id, note, keep_card=keep)
    if not ok:
        return {"ok": False, "reason": f"冲突记录不存在或裁决失败: {conflict_id}"}
    conflict = dual.cards.get_conflict(conflict_id) or {}
    card_id = conflict.get("card_id", "")
    if card_id:
        try:
            if keep:
                dual.staging.update_metadata(
                    card_id, {"card_id": card_id, "status": STATUS_STAGING})
            else:
                dual.staging.delete_card(card_id)
        except Exception as e:
            print(f"[DualKB] 向量侧状态同步失败（SQL 已裁决）: {e}")
    emit("knowledge_card_conflict", status=STATUS_SUCCESS if keep else STATUS_DEGRADED,
         metadata={"conflict_id": conflict_id, "card_id": card_id,
                   "resolution": "KEEP" if keep else "DISCARD", "note": note[:200]})
    return {"ok": True, "conflict_id": conflict_id, "card_id": card_id,
            "resolution": "KEEP" if keep else "DISCARD",
            "remaining_pending": len(dual.cards.pending_conflicts())}


def promote_card(card_id: str, reviewer: str,
                 dual: DualKnowledgeStore | None = None) -> dict:
    """人工确认晋升（Golden KB 唯一写入口）。"""
    dual = dual or get_dual_store()
    return dual.promote_card(card_id, reviewer)


def rebuild_card_from_row(row: dict) -> KnowledgeCard:
    """SQL 行 → KnowledgeCard（治理侧展示与晋升共用）。"""
    import json

    def _loads(raw, default):
        if not raw:
            return default
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return default

    return KnowledgeCard(
        card_id=row.get("card_id", ""),
        standardized_query=row.get("standardized_query", ""),
        atomic_conclusion=row.get("atomic_conclusion", ""),
        domain_tags=_loads(row.get("domain_tags"), []),
        boundary_conditions=[
            BoundaryCondition(**b) for b in _loads(row.get("boundary_conditions"), [])],
        citations=[CitationSource(**c) for c in row.get("citations", [])],
        confidence_score=float(row.get("confidence_score", 0.0) or 0.0),
        independent_source_count=int(row.get("independent_source_count", 0) or 0),
        hit_count=int(row.get("hit_count", 0) or 0),
        status=row.get("status", STATUS_STAGING),
    )
