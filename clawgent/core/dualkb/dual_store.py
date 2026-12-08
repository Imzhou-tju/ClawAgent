"""冷热双库管理器：读路径（降权衰减混合检索）与写路径（三级准入漏斗）。

与代码现状的适配点（方案落地的对账结论）：

1. Golden KB 不新建集合，直接复用现有 Chroma `clawgent_knowledge`
   （clawgent/core/rag/vector_store.py）。Agent 进程只读；唯一写入口是
   本文件的 promote_card —— 即方案里的「离线审核流水线」，人工确认后才执行。
2. Staging KB 是同一 persist_directory 下的新集合 `clawgent_staging`，
   卡片元数据（TTL / hit_count / 信源 / 冲突）落 SQLite，两边以 card_id 关联。
3. confidence_score 不来自模型自评：research/state.py 删过启发式打分，
   这里用「证据逐字校验通过率」由程序计算，阈值 DUAL_KB_MIN_CONFIDENCE。
4. 读路径不做 Cross-Encoder 重排：研究链路的 Golden 候选经 rag_search
   进来时已带 rerank_score，Staging 候选用向量相似度；再叠一次远程
   rerank 等于给读路径加网络依赖，降级为「相似度 × 权威度 × 时间衰减」。
5. 所有外部协作者（golden / staging / extractor）都从构造函数注入，
   测试用 fake 组件跑通全部分支，不需要网络与 API Key。
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from .. import config
from ..audit import (
    KNOWLEDGE_CARD,
    KNOWLEDGE_CARD_CONFLICT,
    KNOWLEDGE_CARD_PROMOTED,
    STATUS_DEGRADED,
    STATUS_FAILED,
    STATUS_SUCCESS,
    emit,
)
from .boundary import (
    BoundaryCheckResult,
    NormalizedBoundary,
    boundaries_from_dicts,
    boundaries_from_metadata_json,
    check_boundary_compatibility,
    extract_query_conditions,
    parse_boundaries_from_card_text,
)
from .cards import (
    STATUS_CONFLICT_PENDING,
    STATUS_STAGING,
    STATUS_SUPERSEDED,
    TIER_GOLDEN,
    TIER_STAGING,
    BoundaryCondition,
    CardExtractionError,
    CitationSource,
    KnowledgeCard,
    card_metadata,
    format_staging_tier_tag,
    make_card_id,
    render_card_text,
)
from .source_dedup import evaluate_independent_sources, normalize_domain
from .store import KnowledgeCardStore, get_card_store

# 向量库返回的是距离分（与 vector_store.py 的 1 - distance 回退口径一致），
# 统一换算成相似度再进衰减公式
def _to_similarity(distance: float) -> float:
    try:
        return max(0.0, min(1.0, 1.0 - float(distance)))
    except (TypeError, ValueError):
        return 0.0


def extract_domain(url: str, provider: str = "") -> str:
    """独立信源标识：优先根域名（去 www.），无 URL 时退到 provider / 来源类型。"""
    raw = (url or "").strip()
    if raw:
        host = normalize_domain(urlparse(raw).netloc)
        if host:
            return host
    return normalize_domain(provider)


def decay_factor(age_days: float, hit_count: int) -> float:
    """时间衰减：命中越多衰减越慢（越用越保鲜的记忆效应）。"""
    return math.exp(-config.DUAL_KB_DECAY_LAMBDA * (max(0.0, age_days)
                                                    / (1.0 + math.log1p(max(0, hit_count)))))


class DualKnowledgeStore:
    """冷热双库读写隔离与治理管理器。

    依赖注入的协作者接口（测试用 fake 实现即可）：
      golden    .similarity_search_with_score(text, k) -> [(doc, distance)]
                .add_card_document(card_id, text, metadata) -> bool
      staging   .similarity_search_with_score(text, k, where=None)
                .add_card(card_id, text, metadata)
                .update_metadata(card_id, metadata)
                .delete_card(card_id)
      extractor .ainvoke(payload: dict) -> KnowledgeCard
    """

    def __init__(self, card_store: KnowledgeCardStore | None = None,
                 golden: Any | None = None, staging: Any | None = None,
                 extractor: Any | None = None):
        self.cards = card_store if card_store is not None else get_card_store()
        self._golden = golden
        self._staging = staging
        self._extractor = extractor

    # ---- 惰性构建真实协作者（测试注入 fake 时不会走到这里）----

    @property
    def golden(self) -> Any:
        if self._golden is None:
            self._golden = _GoldenKBAdapter()
        return self._golden

    @property
    def staging(self) -> Any:
        if self._staging is None:
            self._staging = _StagingKBAdapter()
        return self._staging

    @property
    def extractor(self) -> Any:
        if self._extractor is None:
            self._extractor = CardExtractor()
        return self._extractor

    # ==================== 读路径 ====================

    def _resolve_card_boundaries(self, doc: Any, meta: dict) -> list[NormalizedBoundary]:
        """三层回退读取卡片结构化工况边界：
        1. 向量 metadata 中的 boundary_conditions_json（零 SQL 开销）
        2. SQLite 卡片表中的 boundary_conditions
        3. 历史旧卡片正文中的「适用工况: ...」文本兜底解析
        """
        raw_meta = meta.get("boundary_conditions_json")
        if raw_meta:
            parsed = boundaries_from_metadata_json(raw_meta)
            if parsed:
                return parsed

        card_id = str(meta.get("card_id", "") or "")
        if card_id:
            row = self.cards.get_card(card_id)
            if row and row.get("boundary_conditions"):
                parsed = boundaries_from_dicts(_loads(row.get("boundary_conditions")))
                if parsed:
                    return parsed

        content = getattr(doc, "page_content", "") or ""
        return parse_boundaries_from_card_text(content)

    def _check_staging_boundary(
        self,
        doc: Any,
        meta: dict,
        query_conditions: list[NormalizedBoundary],
    ) -> BoundaryCheckResult:
        """读前确定性工况校验门（Conditional Gate）。"""
        if not config.DUAL_KB_BOUNDARY_FILTER_ENABLED or not query_conditions:
            return BoundaryCheckResult(compatible=True)
        card_conds = self._resolve_card_boundaries(doc, meta)
        if not card_conds:
            return BoundaryCheckResult(compatible=True)
        return check_boundary_compatibility(query_conditions, card_conds)

    def _score_staging_hits(
        self,
        staging_hits: list[tuple],
        query_conditions: list[NormalizedBoundary],
        now: datetime,
    ) -> list[dict]:
        """统一执行 Staging 候选的过期过滤、工况校验门与衰减打分。"""
        scored: list[dict] = []
        now_ts = now.timestamp()
        for doc, score in staging_hits:
            meta = getattr(doc, "metadata", {}) or {}
            expires_ts = float(meta.get("expires_at_ts", 0) or 0)
            if expires_ts and expires_ts <= now_ts:
                continue

            check = self._check_staging_boundary(doc, meta, query_conditions)
            mismatch_penalty = 1.0
            if not check.compatible:
                emit(KNOWLEDGE_CARD, status=STATUS_DEGRADED, metadata={
                    "card_id": str(meta.get("card_id", "")),
                    "result": "BOUNDARY_FILTERED",
                    "mode": config.DUAL_KB_BOUNDARY_MISMATCH_MODE,
                    "reason": check.reason[:200],
                })
                if config.DUAL_KB_BOUNDARY_MISMATCH_MODE != "downgrade":
                    continue  # 默认 drop：硬剔除工况越界卡片
                mismatch_penalty = config.DUAL_KB_BOUNDARY_MISMATCH_PENALTY

            created_ts = float(meta.get("created_at_ts", 0) or 0)
            age_days = max(0.0, (now_ts - created_ts) / 86400.0) if created_ts else 0.0
            hit_count = int(meta.get("hit_count", 0) or 0)
            sim = _to_similarity(score)
            decay = decay_factor(age_days, hit_count)
            scored.append({
                "doc": doc,
                "meta": meta,
                "tier": TIER_STAGING,
                "alpha": config.DUAL_KB_ALPHA_STAGING,
                "decay": decay,
                "raw_score": sim,
                "final_score": sim * config.DUAL_KB_ALPHA_STAGING * decay * mismatch_penalty,
                "boundary_mismatch": not check.compatible,
                "boundary_mismatch_reason": check.reason,
            })
        return scored

    async def retrieve_with_decay(self, query: str, top_k: int | None = None
                                  ) -> list[dict]:
        """双库并发召回 → 工况边界硬过滤 → 权威度 × 时间衰减打分 → 排序截断。"""
        top_k = top_k or config.DUAL_KB_RETRIEVE_TOP_K
        now = datetime.now(timezone.utc)
        query_conditions = (
            extract_query_conditions(query)
            if config.DUAL_KB_BOUNDARY_FILTER_ENABLED
            else []
        )
        # 有显式工况条件时扩大 Staging 初召回池，避免越界卡挤占正确工况卡名额
        staging_fetch_k = max(top_k * 3, 6) if query_conditions else top_k * 2

        golden_hits: list[tuple] = []
        staging_hits: list[tuple] = []
        try:
            golden_hits, staging_hits = await asyncio.gather(
                asyncio.to_thread(self.golden.similarity_search_with_score,
                                  query, top_k * 2),
                asyncio.to_thread(self.staging.similarity_search_with_score,
                                  query, staging_fetch_k,
                                  {"status": STATUS_STAGING}),
                return_exceptions=True,
            )
        except Exception as e:
            print(f"[DualKB] 双库召回异常: {e}")
        golden_hits = golden_hits if isinstance(golden_hits, list) else []
        staging_hits = staging_hits if isinstance(staging_hits, list) else []

        candidates: list[dict] = [
            {
                "doc": doc, "tier": TIER_GOLDEN, "alpha": 1.0,
                "decay": 1.0, "raw_score": _to_similarity(score),
                "final_score": _to_similarity(score),
                "boundary_mismatch": False, "boundary_mismatch_reason": "",
            }
            for doc, score in golden_hits
        ]
        for item in self._score_staging_hits(staging_hits, query_conditions, now):
            item.pop("meta", None)
            candidates.append(item)

        candidates.sort(key=lambda c: c["final_score"], reverse=True)
        return candidates[:top_k]

    async def retrieve_with_weighted_rrf(
        self,
        query: str,
        top_k: int | None = None,
        rrf_k: int | None = None,
    ) -> list[dict]:
        """统一加权 RRF 融合：Golden 与 Staging 各自独立排序后再融合，消除跨量纲漂移。"""
        top_k = top_k or config.DUAL_KB_RETRIEVE_TOP_K
        k_val = int(rrf_k or config.DUAL_KB_RRF_K)
        now = datetime.now(timezone.utc)
        query_conditions = (
            extract_query_conditions(query)
            if config.DUAL_KB_BOUNDARY_FILTER_ENABLED
            else []
        )
        staging_fetch_k = max(top_k * 3, 6) if query_conditions else top_k * 2

        golden_hits: list[tuple] = []
        staging_hits: list[tuple] = []
        try:
            golden_hits, staging_hits = await asyncio.gather(
                asyncio.to_thread(self.golden.similarity_search_with_score, query, top_k * 2),
                asyncio.to_thread(
                    self.staging.similarity_search_with_score,
                    query, staging_fetch_k, {"status": STATUS_STAGING},
                ),
                return_exceptions=True,
            )
        except Exception as e:
            print(f"[DualKB] 加权 RRF 召回异常: {e}")
        golden_hits = golden_hits if isinstance(golden_hits, list) else []
        staging_hits = staging_hits if isinstance(staging_hits, list) else []

        golden_ranked = sorted(
            golden_hits, key=lambda pair: _to_similarity(pair[1]), reverse=True,
        )
        staging_ranked = sorted(
            self._score_staging_hits(staging_hits, query_conditions, now),
            key=lambda item: item["final_score"],
            reverse=True,
        )

        merged: list[dict] = []
        for rank, (doc, score) in enumerate(golden_ranked, 1):
            sim = _to_similarity(score)
            rrf_score = 1.0 / (k_val + rank)
            merged.append({
                "doc": doc, "tier": TIER_GOLDEN, "alpha": 1.0,
                "decay": 1.0, "raw_score": sim,
                "final_score": rrf_score, "rrf_score": rrf_score,
                "boundary_mismatch": False, "boundary_mismatch_reason": "",
            })
        for rank, item in enumerate(staging_ranked, 1):
            item.pop("meta", None)
            penalty = (
                config.DUAL_KB_BOUNDARY_MISMATCH_PENALTY
                if item["boundary_mismatch"]
                else 1.0
            )
            weight = item["alpha"] * item["decay"] * penalty
            rrf_score = weight / (k_val + rank)
            item["rrf_score"] = rrf_score
            item["final_score"] = rrf_score
            merged.append(item)

        merged.sort(key=lambda c: c["rrf_score"], reverse=True)
        return merged[:top_k]

    async def fast_match_promoted_card(
        self,
        query: str,
        threshold: float | None = None,
    ) -> dict | None:
        """已晋升黄金卡快筛：高相似且通过工况硬校验时直接复用，减少重复外部调研。"""
        th = config.DUAL_KB_FAST_MATCH_THRESHOLD if threshold is None else float(threshold)
        query_conditions = (
            extract_query_conditions(query)
            if config.DUAL_KB_BOUNDARY_FILTER_ENABLED
            else []
        )
        try:
            hits = await asyncio.to_thread(
                self.golden.similarity_search_with_score, query, 3
            )
        except Exception as e:
            print(f"[DualKB] 黄金卡快筛异常: {e}")
            return None

        for doc, dist in hits or []:
            meta = getattr(doc, "metadata", {}) or {}
            if not meta.get("promoted_from_staging"):
                continue
            sim = _to_similarity(dist)
            if sim < th:
                continue
            check = self._check_staging_boundary(doc, meta, query_conditions)
            if not check.compatible:
                continue
            return {
                "card_id": str(meta.get("card_id", "")),
                "similarity": sim,
                "content": getattr(doc, "page_content", "") or "",
                "tier": TIER_GOLDEN,
                "metadata": meta,
            }
        return None

    def expand_linked_cards(self, card_ids: list[str], limit: int = 5) -> list[dict]:
        """按 SQLite 1-hop 邻接表带出同实体关联卡片。"""
        return self.cards.get_linked_cards(card_ids, limit=limit)

    async def staging_candidates_for_search(self, query: str, top_k: int | None = None
                                            ) -> list[dict]:
        """给研究链路 hybrid_search 用的 Staging 通道（带工况硬过滤与衰减排序）。"""
        top_k = top_k or config.DUAL_KB_RETRIEVE_TOP_K
        now = datetime.now(timezone.utc)
        query_conditions = (
            extract_query_conditions(query)
            if config.DUAL_KB_BOUNDARY_FILTER_ENABLED
            else []
        )
        fetch_k = max(top_k * 3, 6) if query_conditions else top_k * 2
        try:
            hits = await asyncio.to_thread(
                self.staging.similarity_search_with_score,
                query, fetch_k, {"status": STATUS_STAGING})
        except Exception as e:
            print(f"[DualKB] Staging 召回失败: {e}")
            return []

        out: list[dict] = []
        for item in self._score_staging_hits(hits, query_conditions, now):
            card_id = str(item["meta"].get("card_id", ""))
            entry = {
                "url": f"local://card:{card_id}",
                "title": f"知识卡片 {card_id}（历史调研沉淀）",
                "snippet": getattr(item["doc"], "page_content", "") or "",
                "search_query": query,
                "source": "staging_card",
                "kb_tier": TIER_STAGING,
                "card_id": card_id,
                "score": item["final_score"],
            }
            if item["boundary_mismatch"]:
                entry["boundary_mismatch"] = True
                entry["boundary_mismatch_reason"] = item["boundary_mismatch_reason"]
            out.append(entry)

        out.sort(key=lambda item: item["score"], reverse=True)
        return out[:top_k]

    @staticmethod
    def format_tiered_context(ranked_items: list[dict]) -> str:
        """组装带显式信任等级隔离标签的 Prompt 上下文。"""
        blocks: list[str] = []
        for idx, item in enumerate(ranked_items, 1):
            doc = item.get("doc")
            content = getattr(doc, "page_content", "") if doc is not None else ""
            if item.get("tier") == TIER_GOLDEN:
                tag = "[Tier-1: 核心权威标准库]"
            else:
                card_id = (getattr(doc, "metadata", {}) or {}).get("card_id", "")
                mismatch = (
                    item.get("boundary_mismatch_reason", "工况不匹配")
                    if item.get("boundary_mismatch")
                    else ""
                )
                tag = format_staging_tier_tag(card_id, mismatch)
            blocks.append(
                f"--- 证据 #{idx} {tag} (综合得分: {item.get('final_score', 0.0):.3f}) ---\n{content}")
        return "\n\n".join(blocks)

    # ==================== 写路径：三级准入漏斗 ====================

    async def async_write_back_pipeline(
        self,
        sub_query: str,
        verified_answer: str,
        raw_citations: list[dict],
        judge_meta: dict,
        run_id: str = "",
        claim_id: str = "",
    ) -> str:
        """旁路异步执行，任何一级不通过即丢弃；本方法永不抛异常。

        返回准入结果字符串（INSERTED / MERGED / FUSED / SKIPPED / REJECTED / ERROR），
        同时落 KNOWLEDGE_CARD 审计事件，便于按 run 追溯「哪条调研沉淀进了哪张卡」。
        """
        try:
            citations = [CitationSource(**c) for c in raw_citations if isinstance(c, dict)]

            # ---- Stage 1：硬规则准入（零 LLM 开销）----
            # 根域名去重 + 内容指纹聚类 + 信源权威加权（防多站转载同源错文穿透）
            source_eval = evaluate_independent_sources(citations)
            if source_eval.cluster_count < config.DUAL_KB_MIN_INDEPENDENT_SOURCES:
                if source_eval.duplicate_clusters:
                    merged_desc = "; ".join(
                        "+".join(grp) for grp in source_eval.duplicate_clusters
                    )
                    return self._reject(
                        run_id, claim_id, sub_query,
                        f"独立信源不足（疑似同源多站转载归并: {merged_desc}，"
                        f"内容指纹聚类后 {source_eval.cluster_count} < "
                        f"{config.DUAL_KB_MIN_INDEPENDENT_SOURCES}）",
                    )
                return self._reject(
                    run_id, claim_id, sub_query,
                    f"独立信源不足（{source_eval.cluster_count} < "
                    f"{config.DUAL_KB_MIN_INDEPENDENT_SOURCES}）",
                )
            if source_eval.weighted_score < config.DUAL_KB_MIN_WEIGHTED_SOURCES:
                return self._reject(
                    run_id, claim_id, sub_query,
                    f"信源权威加权分不足（{source_eval.weighted_score:.2f} < "
                    f"{config.DUAL_KB_MIN_WEIGHTED_SOURCES:.2f}，低质/转载站点占比过高）",
                )
            confidence = float(judge_meta.get("confidence_score", 0.0) or 0.0)
            if confidence < config.DUAL_KB_MIN_CONFIDENCE:
                return self._reject(run_id, claim_id, sub_query,
                                    f"置信度未达标（{confidence:.2f} < "
                                    f"{config.DUAL_KB_MIN_CONFIDENCE}）")
            if judge_meta.get("has_conflict", True):
                return self._reject(run_id, claim_id, sub_query, "多源交叉比对存在冲突")

            # ---- 结构化提炼为原子知识卡片 ----
            try:
                card = await self.extractor.ainvoke({
                    "sub_query": sub_query,
                    "verified_answer": verified_answer,
                    "citations": [c.model_dump() for c in citations],
                })
            except CardExtractionError as e:
                return self._reject(run_id, claim_id, sub_query, f"卡片提炼失败: {e}")
            card.citations = citations
            card.independent_source_count = source_eval.cluster_count
            card.confidence_score = confidence
            card.origin_run_id = run_id
            card.origin_claim_id = claim_id

            if config.DUAL_KB_REQUIRE_BOUNDARY and not card.boundary_conditions:
                return self._reject(run_id, claim_id, sub_query,
                                    "缺少工科工况边界条件，拒绝入库以防泛化误用")

            card_text = render_card_text(card)

            # ---- Stage 2：Golden KB 反覆盖校验 ----
            golden_hits = await asyncio.to_thread(
                self.golden.similarity_search_with_score, card_text, 1)
            if golden_hits:
                sim = _to_similarity(golden_hits[0][1])
                if sim > config.DUAL_KB_GOLDEN_COVER_THRESHOLD:
                    golden_doc = golden_hits[0][0]
                    doc_id = (getattr(golden_doc, "metadata", {}) or {}).get(
                        "chunk_id", "") or (getattr(golden_doc, "metadata", {}) or {}).get(
                        "document_name", "")
                    self.cards.log_query_alias(sub_query, str(doc_id))
                    return self._emit_result(
                        "SKIPPED", run_id, claim_id, sub_query,
                        f"核心库已覆盖（相似度 {sim:.2f}），仅记录术语映射")

            # ---- Stage 3：Staging 幂等合并 / 双时态版本替代 / 冲突熔断 ----
            staging_hits = await asyncio.to_thread(
                self.staging.similarity_search_with_score,
                card.standardized_query, 1, {"status": STATUS_STAGING})
            if staging_hits:
                sim = _to_similarity(staging_hits[0][1])
                if sim > config.DUAL_KB_STAGING_DEDUP_THRESHOLD:
                    existing = staging_hits[0][0]
                    existing_meta = getattr(existing, "metadata", {}) or {}
                    existing_id = str(existing_meta.get("card_id", ""))
                    existing_text = getattr(existing, "page_content", "") or ""
                    relation = await self._classify_conclusion_relation(existing_text, card)
                    if relation == "CONSISTENT":
                        self.cards.merge_citations_and_extend_ttl(
                            existing_id, citations, config.DUAL_KB_TTL_EXTEND_DAYS)
                        return self._emit_result(
                            "MERGED", run_id, claim_id, sub_query,
                            f"与存量卡片 {existing_id} 一致，已合并信源并续期 "
                            f"{config.DUAL_KB_TTL_EXTEND_DAYS} 天")
                    if relation == "SUPERSEDED":
                        # 双时态版本替代：旧卡置 SUPERSEDED 退出召回，新卡建链入池
                        base_id = make_card_id(card.standardized_query)
                        card.card_id = (
                            f"{base_id}_v{int(datetime.now(timezone.utc).timestamp())}"
                            if base_id == existing_id
                            else base_id
                        )
                        card.status = STATUS_STAGING
                        self.cards.supersede_card(existing_id, card)
                        await self._update_staging_status(existing_id, STATUS_SUPERSEDED)
                        await asyncio.to_thread(
                            self.staging.add_card, card.card_id, card_text, card_metadata(card)
                        )
                        return self._emit_result(
                            "SUPERSEDED", run_id, claim_id, sub_query,
                            f"新版本卡片 {card.card_id} 已替代旧卡 {existing_id}（旧卡归档退出召回）")
                    self.cards.update_card_status(existing_id, STATUS_CONFLICT_PENDING)
                    await self._update_staging_status(existing_id, STATUS_CONFLICT_PENDING)
                    conflict_id = self.cards.log_conflict(
                        existing_id, "", f"新调研结论与存量卡片冲突: {sub_query[:200]}")
                    emit(KNOWLEDGE_CARD_CONFLICT, status=STATUS_DEGRADED, metadata={
                        "card_id": existing_id, "conflict_id": conflict_id,
                        "similarity": round(sim, 3), "run_id": run_id,
                        "reason": "结论冲突，存量卡片暂停召回，等待人工裁决",
                    })
                    return self._emit_result(
                        "FUSED", run_id, claim_id, sub_query,
                        f"与存量卡片 {existing_id} 结论冲突，已熔断隔离待人工裁决")

            # ---- 全部通过：写入 Staging ----
            card.card_id = make_card_id(card.standardized_query)
            card.status = STATUS_STAGING
            self.cards.insert_card(card)
            await asyncio.to_thread(self.staging.add_card, card.card_id, card_text,
                                    card_metadata(card))
            return self._emit_result(
                "INSERTED", run_id, claim_id, sub_query,
                f"新知识卡片 {card.card_id} 已写入动态经验池"
                f"（TTL {config.DUAL_KB_TTL_DAYS} 天）")

        except Exception as e:  # 旁路任务异常只记审计，绝不影响主进程
            print(f"[DualKB] 异步回写失败: {e}")
            emit(KNOWLEDGE_CARD, status=STATUS_FAILED, metadata={
                "run_id": run_id, "claim_id": claim_id, "result": "ERROR",
                "reason": str(e)[:200]})
            return f"ERROR: 异步回写失败 - {e}"

    async def _update_staging_status(self, card_id: str, new_status: str) -> None:
        """同步更新向量集合里的卡片状态（CONFLICT_PENDING / SUPERSEDED）。"""
        try:
            meta = {"card_id": card_id, "status": new_status}
            await asyncio.to_thread(self.staging.update_metadata, card_id, meta)
        except Exception as e:
            print(f"[DualKB] 向量侧状态更新失败（SQL 已更新为 {new_status}）: {e}")

    @staticmethod
    def _detect_standard_supersession(existing_text: str, new_card: KnowledgeCard) -> bool:
        """确定性标准版本替代探测：同标准族且新卡年份严格晚于旧卡年份。"""
        old_stds = [
            c for c in extract_query_conditions(existing_text)
            if c.metric_key == "standard_code" and c.standard_family and c.standard_year
        ]
        if not old_stds:
            return False
        new_stds = [
            c for c in boundaries_from_dicts(new_card.boundary_conditions)
            if c.metric_key == "standard_code" and c.standard_family and c.standard_year
        ]
        for ns in new_stds:
            for os_ in old_stds:
                if ns.standard_family == os_.standard_family and int(ns.standard_year) > int(os_.standard_year):
                    return True
        return False

    async def _classify_conclusion_relation(
        self,
        existing_text: str,
        new_card: KnowledgeCard,
    ) -> str:
        """三分类存量关系：CONSISTENT / SUPERSEDED / CONFLICT。

        先走零 LLM 的标准版本年份比对；未命中时优先调用三分类 acheck_relation，
        若协作者仅实现旧二分类 acheck_consistency 则无缝降级兼容。
        """
        if self._detect_standard_supersession(existing_text, new_card):
            return "SUPERSEDED"
        try:
            if hasattr(self.extractor, "acheck_relation"):
                rel = str(
                    await self.extractor.acheck_relation(
                        existing_text, new_card.atomic_conclusion
                    )
                    or "CONFLICT"
                ).strip().upper()
                if rel in ("CONSISTENT", "SUPERSEDED", "CONFLICT"):
                    return rel
                return "CONFLICT"
            ok = await self.extractor.acheck_consistency(
                existing_text, new_card.atomic_conclusion
            )
            return "CONSISTENT" if ok else "CONFLICT"
        except Exception as e:
            print(f"[DualKB] 关系判定失败，按冲突处理: {e}")
            return "CONFLICT"

    def _reject(self, run_id: str, claim_id: str, sub_query: str, reason: str) -> str:
        emit(KNOWLEDGE_CARD, status=STATUS_DEGRADED, metadata={
            "run_id": run_id, "claim_id": claim_id, "result": "REJECTED",
            "reason": reason[:200]})
        return f"REJECTED: {reason}"

    def _emit_result(self, result: str, run_id: str, claim_id: str,
                     sub_query: str, detail: str) -> str:
        emit(KNOWLEDGE_CARD, status=STATUS_SUCCESS, metadata={
            "run_id": run_id, "claim_id": claim_id, "result": result,
            "reason": detail[:200]})
        return f"{result}: {detail}"

    # ==================== 生命周期治理 ====================

    def promote_card(self, card_id: str, reviewer: str) -> dict:
        """人工确认晋升：卡片嵌入 Golden KB，状态置 PROMOTED，Staging 移除。

        这是 Golden KB 的唯一写入口（对应方案的离线审核流水线）。
        晋升是事务性两步：先写 Golden 集合，成功后才改 SQL 状态并删 Staging；
        Golden 写失败时保持 STAGING 不动，卡片仍留在动态池可被召回。
        """
        card_row = self.cards.get_card(card_id)
        if not card_row:
            return {"ok": False, "reason": f"卡片不存在: {card_id}"}
        if card_row.get("status") != STATUS_STAGING:
            return {"ok": False,
                    "reason": f"卡片状态为 {card_row.get('status')}，只有 STAGING 可晋升"}

        boundary = [BoundaryCondition(**b)
                    for b in _loads(card_row.get("boundary_conditions"))]
        card = KnowledgeCard(
            card_id=card_id,
            standardized_query=card_row.get("standardized_query", ""),
            atomic_conclusion=card_row.get("atomic_conclusion", ""),
            domain_tags=_loads(card_row.get("domain_tags")),
            boundary_conditions=boundary,
            citations=[CitationSource(**c) for c in card_row.get("citations", [])],
            confidence_score=float(card_row.get("confidence_score", 0.0) or 0.0),
            independent_source_count=int(card_row.get("independent_source_count", 0) or 0),
            hit_count=int(card_row.get("hit_count", 0) or 0),
        )
        card_text = render_card_text(card)
        meta = card_metadata(card)
        meta["promoted_from_staging"] = True

        if not self.golden.add_card_document(card_id, card_text, meta):
            return {"ok": False, "reason": "写入 Golden KB 失败，卡片保留在动态池"}

        self.cards.mark_promoted(card_id, reviewer)
        try:
            self.staging.delete_card(card_id)
        except Exception as e:
            print(f"[DualKB] Staging 删除失败（不影响晋升结果）: {e}")
        emit(KNOWLEDGE_CARD_PROMOTED, status=STATUS_SUCCESS, metadata={
            "card_id": card_id, "reviewer": reviewer,
            "hit_count": card.hit_count,
            "independent_source_count": card.independent_source_count,
        })
        return {"ok": True, "card_id": card_id, "reviewer": reviewer}

    def track_hits(self, card_ids: list[str]) -> int:
        """报告实际引用了卡片 → hit_count + 1（只统计 STAGING 卡片）。"""
        return self.cards.increment_hit_counts(card_ids)

    def stats(self) -> dict:
        base = self.cards.stats()
        try:
            base["staging_collection_count"] = self.staging.count()
        except Exception:
            base["staging_collection_count"] = -1
        return base


def _loads(raw: Any) -> Any:
    import json
    if not raw:
        return []
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return []


# ---------------------------------------------------------------------------
# 真实协作者适配器
# ---------------------------------------------------------------------------

class _GoldenKBAdapter:
    """Golden KB = 现有两级集合。卡片晋升时同时写父块与子切片集合，
    保证 vector_store.search() 命中后能按 parent_chunk_id 回溯到完整卡片。"""

    def __init__(self) -> None:
        from ..rag.vector_store import SimpleVectorStore
        self._vs = SimpleVectorStore()

    def similarity_search_with_score(self, text: str, k: int) -> list[tuple]:
        return self._vs.vector_store.similarity_search_with_score(text, k=k)

    def add_card_document(self, card_id: str, text: str, metadata: dict) -> bool:
        try:
            child_meta = dict(
                metadata,
                parent_chunk_id=card_id,
                chunk_id=card_id,
                document_name=f"知识卡片:{card_id}",
                raw_text=text,
            )
            self._vs._parent_store._collection.add(
                ids=[card_id], documents=[text], metadatas=[dict(metadata)])
            self._vs.vector_store._collection.add(
                ids=[card_id], documents=[text], metadatas=[child_meta])
            # 晋升后热刷新内存 BM25，立即可通过精确标准号/牌号关键词命中
            self._vs.append_document_to_bm25(card_id, text, child_meta)
            return True
        except Exception as e:
            print(f"[DualKB] Golden 写入失败: {e}")
            return False


class _StagingKBAdapter:
    """Staging KB = 同一 persist_directory 下的 clawgent_staging 集合。"""

    def __init__(self) -> None:
        from langchain_chroma import Chroma
        from ..rag.vector_store import SimpleVectorStore
        vs = SimpleVectorStore()
        self._collection = Chroma(
            collection_name=config.DUAL_KB_STAGING_COLLECTION,
            embedding_function=vs.embeddings,
            persist_directory=str(vs.index_dir),
        )

    def similarity_search_with_score(self, text: str, k: int,
                                     where: dict | None = None) -> list[tuple]:
        return self._collection.similarity_search_with_score(text, k=k, filter=where)

    def add_card(self, card_id: str, text: str, metadata: dict) -> None:
        self._collection.add_texts(texts=[text], metadatas=[dict(metadata)],
                                   ids=[card_id])

    def update_metadata(self, card_id: str, metadata: dict) -> None:
        try:
            self._collection._collection.update(ids=[card_id],
                                                metadatas=[dict(metadata)])
        except Exception:
            # 部分更新不可用时退化为删后重写（id 不变，向量重新计算）
            self._collection.delete(ids=[card_id])
            raise

    def delete_card(self, card_id: str) -> None:
        self._collection.delete(ids=[card_id])

    def count(self) -> int:
        return int(self._collection._collection.count())


# ---------------------------------------------------------------------------
# 结构化提炼器（LLM）
# ---------------------------------------------------------------------------

_EXTRACT_PROMPT = """你是工程知识结构化提炼器。把一次经过多源交叉验证的调研结论，
提炼成一张原子知识卡片。只输出 JSON，不要任何解释。

调研子问题: {sub_query}

已验证结论（逐字有引文支撑）:
{verified_answer}

独立信源（含原文摘录）:
{citations}

提炼要求:
1. standardized_query: 把子问题消岐、标准化成一句可独立检索的工程问题
2. atomic_conclusion: 无歧义的结论陈述，数值结论必须带单位；引文里没有的内容不许写
3. domain_tags: 2-4 个领域标签，如 ['化工管道', '316L不锈钢', '腐蚀速率']
4. boundary_conditions: 该结论成立的工况前提（温度/压力/介质/pH/浓度/标准号/适用材料）。
   工科结论没有边界条件就是危险知识，确实没有可标注的边界时返回空数组
5. 每条 boundary_condition 给出 parameter（参数名）与 value_range（优先给出带单位的明确数值区间或标准号，如 '20°C ~ 80°C'、'<= 2.5 MPa'、'GB/T 150.3-2024'）

严格只输出如下 JSON:
{{"standardized_query": "...", "atomic_conclusion": "...",
  "domain_tags": ["..."],
  "boundary_conditions": [{{"parameter": "...", "value_range": "..."}}]}}"""

_RELATION_PROMPT = """判断新结论相对于存量工程卡片的关系，严格三选一：
- CONSISTENT：结论一致，或新结论是对存量卡片的补充细化；
- SUPERSEDED：明确是更新版本的标准/规范/工艺替代了旧版本（旧版已过时失效）；
- CONFLICT：同代标准或同工况下存在数值方向、适用边界或结论主张的实质矛盾。

存量卡片:
{existing}

新结论:
{new}

拿不准时判 CONFLICT。严格只输出 JSON: {{"relation": "CONSISTENT" | "SUPERSEDED" | "CONFLICT"}}"""


class CardExtractor:
    """用 RAG_LLM 配置的轻量模型做结构化提炼（prompt → JSON → pydantic 校验）。

    不走 with_structured_output：RAG_LLM 是 OpenAI 兼容接口
    （ SiliconFlow / sophnet 等第三方 ），不保证支持 function calling，
    与项目里其余 LLM 调用保持同一口径（reliable_llm_call + 正则取 JSON）。
    """

    def __init__(self, llm: Any | None = None) -> None:
        self._llm = llm

    @property
    def llm(self) -> Any:
        if self._llm is None:
            from langchain_openai import ChatOpenAI
            self._llm = ChatOpenAI(
                model=config.RAG_LLM_MODEL,
                api_key=config.RAG_LLM_API_KEY,
                base_url=config.RAG_LLM_BASE_URL,
                temperature=0.1,
                request_timeout=config.DUAL_KB_LLM_TIMEOUT,
            )
        return self._llm

    async def ainvoke(self, payload: dict) -> KnowledgeCard:
        card = await asyncio.to_thread(self._extract_sync, payload)
        if card is None:
            raise CardExtractionError("提炼调用失败（重试/熔断后降级）")
        return card

    async def acheck_consistency(self, existing_text: str, new_conclusion: str) -> bool:
        rel = await self.acheck_relation(existing_text, new_conclusion)
        return rel == "CONSISTENT"

    async def acheck_relation(self, existing_text: str, new_conclusion: str) -> str:
        return await asyncio.to_thread(self._relation_sync, existing_text, new_conclusion)

    def _extract_sync(self, payload: dict) -> KnowledgeCard | None:
        import json
        import re

        from ..research.reliability import reliable_llm_call

        citations_text = "\n".join(
            f"- [{c.get('domain', '')}] {c.get('snippet', '')[:400]}"
            for c in payload.get("citations", [])[:6]
        ) or "（无引文）"
        prompt = _EXTRACT_PROMPT.format(
            sub_query=payload.get("sub_query", ""),
            verified_answer=payload.get("verified_answer", ""),
            citations=citations_text,
        )

        def _parse(raw: str) -> KnowledgeCard:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if not m:
                raise ValueError(f"无法从输出中提取 JSON: {raw[:200]}")
            data = json.loads(m.group(0))
            return KnowledgeCard(
                standardized_query=str(data.get("standardized_query", "")).strip(),
                atomic_conclusion=str(data.get("atomic_conclusion", "")).strip(),
                domain_tags=[str(t) for t in data.get("domain_tags", []) if str(t).strip()],
                boundary_conditions=[
                    BoundaryCondition(
                        parameter=str(b.get("parameter", "")).strip(),
                        value_range=str(b.get("value_range", "")).strip(),
                    )
                    for b in data.get("boundary_conditions", [])
                    if isinstance(b, dict) and str(b.get("parameter", "")).strip()
                ],
            )

        try:
            raw = reliable_llm_call(
                "knowledge_card_extract", prompt, llm=self.llm,
                fallback=None, query=payload.get("sub_query", "")[:200],
                context={"sub_query": payload.get("sub_query", "")[:200]})
            if raw is None:
                return None
            card = _parse(str(raw))
            if not card.standardized_query or not card.atomic_conclusion:
                raise ValueError("提炼结果缺少 standardized_query 或 atomic_conclusion")
            return card
        except Exception as e:
            print(f"[DualKB] 卡片提炼/解析失败: {e}")
            return None

    def _relation_sync(self, existing_text: str, new_conclusion: str) -> str:
        import json
        import re

        from ..research.reliability import reliable_llm_call

        prompt = _RELATION_PROMPT.format(
            existing=existing_text[:1500], new=new_conclusion[:800])

        def _parse(raw: str) -> str:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if not m:
                raise ValueError(f"无法从输出中提取 JSON: {raw[:200]}")
            data = json.loads(m.group(0))
            rel = str(data.get("relation", "") or "").strip().upper()
            if rel in ("CONSISTENT", "SUPERSEDED", "CONFLICT"):
                return rel
            return "CONSISTENT" if data.get("consistent") else "CONFLICT"

        try:
            raw = reliable_llm_call(
                "knowledge_card_consistency", prompt, llm=self.llm,
                fallback=None, query=new_conclusion[:200],
                context={"existing": existing_text[:200]})
            if raw is None:
                return "CONFLICT"
            return _parse(str(raw))
        except Exception as e:
            print(f"[DualKB] 关系判定失败: {e}")
            return "CONFLICT"


_store: DualKnowledgeStore | None = None
_store_lock = None


def get_dual_store() -> DualKnowledgeStore:
    """全局单例（惰性创建真实协作者）。"""
    global _store, _store_lock
    if _store_lock is None:
        import threading
        _store_lock = threading.Lock()
    with _store_lock:
        if _store is None:
            _store = DualKnowledgeStore()
        return _store
