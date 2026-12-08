"""冷热双库离线测试：三级准入漏斗 / 衰减检索 / SQLite 元数据 / 治理闭环。

全部用 fake 协作者（向量集合 + 提炼器），不联网、不需要 API Key。
约定：fake 向量集合的分数是「距离分」（与 vector_store.py 的 1 - distance
回退口径一致），0.1 表示相似度 0.9。
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone

import pytest

from clawgent.core import config
from clawgent.core.dualkb.boundary import (
    check_boundary_compatibility,
    extract_query_conditions,
    parse_boundary_condition,
)
from clawgent.core.dualkb.cards import (
    STATUS_CONFLICT_PENDING,
    STATUS_EXPIRED,
    STATUS_PROMOTED,
    STATUS_STAGING,
    BoundaryCondition,
    CitationSource,
    KnowledgeCard,
    card_metadata,
    make_card_id,
    render_card_text,
)
from clawgent.core.dualkb.dual_store import (
    DualKnowledgeStore,
    decay_factor,
    extract_domain,
)
from clawgent.core.dualkb.governance import (
    render_review_markdown,
    resolve_conflict,
    run_promotion_scan,
    run_ttl_eviction,
)
from clawgent.core.dualkb.source_dedup import (
    classify_source_tier,
    evaluate_independent_sources,
    snippet_similarity,
)
from clawgent.core.dualkb.store import KnowledgeCardStore
from clawgent.core.dualkb.writeback import WriteBackWorker, build_candidate_cards


@pytest.fixture(autouse=True)
def _no_audit(monkeypatch):
    """双库测试不写审计 JSONL（emit 仍可安全调用，只是不落盘）。"""
    monkeypatch.setattr(config, "AUDIT_ENABLED", False)


# ---------------------------------------------------------------------------
# fake 协作者
# ---------------------------------------------------------------------------

class FakeDoc:
    def __init__(self, page_content: str, metadata: dict | None = None):
        self.page_content = page_content
        self.metadata = metadata or {}


class FakeGolden:
    """按查询词子串命中预置结果；add_card_document 记录晋升写入。"""

    def __init__(self, hits: dict | None = None):
        self.hits = hits or {}
        self.added: list[tuple] = []

    def similarity_search_with_score(self, text: str, k: int):
        for key, hit in self.hits.items():
            if key in text:
                return hit[:k]
        return []

    def add_card_document(self, card_id: str, text: str, metadata: dict) -> bool:
        self.added.append((card_id, text, metadata))
        return True


class FakeStaging:
    def __init__(self, hits: dict | None = None):
        self.hits = hits or {}
        self.cards: dict[str, dict] = {}       # card_id → metadata
        self.texts: dict[str, str] = {}
        self.deleted: list[str] = []

    def similarity_search_with_score(self, text: str, k: int, where: dict | None = None):
        hits: list[tuple] = []
        for key, hit in self.hits.items():
            if key in text:
                hits.extend(hit)
        hits = hits[:k]
        if where and where.get("status"):
            hits = [h for h in hits
                    if (h[0].metadata or {}).get("status") == where["status"]]
        return hits

    def add_card(self, card_id: str, text: str, metadata: dict) -> None:
        self.cards[card_id] = dict(metadata)
        self.texts[card_id] = text

    def update_metadata(self, card_id: str, metadata: dict) -> None:
        self.cards.setdefault(card_id, {}).update(metadata)

    def delete_card(self, card_id: str) -> None:
        self.deleted.append(card_id)
        self.cards.pop(card_id, None)
        self.texts.pop(card_id, None)

    def count(self) -> int:
        return len(self.cards)


class FakeExtractor:
    """确定性提炼器：把 payload 回写成一张卡片，边界条件固定带一条。"""

    def __init__(self, consistent: bool = True, boundary: list | None = None):
        self.consistent = consistent
        self.boundary = boundary if boundary is not None else [
            BoundaryCondition(parameter="工作温度", value_range="150°C ~ 300°C")]
        self.calls: list[dict] = []

    async def ainvoke(self, payload: dict) -> KnowledgeCard:
        self.calls.append(payload)
        return KnowledgeCard(
            standardized_query=f"标准化: {payload['sub_query']}",
            atomic_conclusion=f"结论: {payload['verified_answer']}",
            domain_tags=["化工管道", "腐蚀速率"],
            boundary_conditions=list(self.boundary),
        )

    async def acheck_consistency(self, existing_text: str, new_conclusion: str) -> bool:
        return self.consistent


def _citations(n: int = 2) -> list[dict]:
    return [
        {
            "source_id": f"s{i}",
            "domain": f"src{i}.example.com",
            "snippet": f"逐字引文 {i}",
            "published_date": "2024",
        }
        for i in range(n)
    ]


def _store(tmp_path) -> KnowledgeCardStore:
    return KnowledgeCardStore(db_path=str(tmp_path / "cards.sqlite3"))


def _dual(tmp_path, golden=None, staging=None, extractor=None) -> DualKnowledgeStore:
    return DualKnowledgeStore(
        card_store=_store(tmp_path),
        golden=golden or FakeGolden(),
        staging=staging or FakeStaging(),
        extractor=extractor or FakeExtractor(),
    )


# ---------------------------------------------------------------------------
# Stage 1：硬规则准入
# ---------------------------------------------------------------------------

class TestStage1HardRules:
    def test_reject_insufficient_independent_sources(self, tmp_path):
        dual = _dual(tmp_path)
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(1), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert result.startswith("REJECTED")
        assert "独立信源不足" in result
        assert dual.staging.cards == {}

    def test_reject_low_confidence(self, tmp_path):
        dual = _dual(tmp_path)
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2),
            {"confidence_score": config.DUAL_KB_MIN_CONFIDENCE - 0.01,
             "has_conflict": False}))
        assert "置信度未达标" in result
        assert dual.staging.cards == {}

    def test_reject_has_conflict(self, tmp_path):
        dual = _dual(tmp_path)
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.99,
                                             "has_conflict": True}))
        assert "多源交叉比对存在冲突" in result

    def test_reject_missing_boundary_conditions(self, tmp_path):
        dual = _dual(tmp_path, extractor=FakeExtractor(boundary=[]))
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert "缺少工科工况边界条件" in result
        assert dual.staging.cards == {}

    def test_boundary_not_required_when_disabled(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "DUAL_KB_REQUIRE_BOUNDARY", False)
        dual = _dual(tmp_path, extractor=FakeExtractor(boundary=[]))
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert result.startswith("INSERTED")


# ---------------------------------------------------------------------------
# Stage 2 / Stage 3 / 正常写入
# ---------------------------------------------------------------------------

class TestAdmissionGate:
    def test_skip_when_golden_covered(self, tmp_path):
        golden = FakeGolden(hits={"子问题": [(FakeDoc("标准条款", {"chunk_id": "doc-1"}), 0.05)]})
        dual = _dual(tmp_path, golden=golden)
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert result.startswith("SKIPPED")
        assert dual.staging.cards == {}
        aliases = dual.cards.list_aliases()
        assert aliases and aliases[0]["golden_doc_id"] == "doc-1"

    def test_golden_below_threshold_still_inserts(self, tmp_path):
        golden = FakeGolden(hits={"任意": [(FakeDoc("边缘相关", {"chunk_id": "doc-1"}), 0.5)]})
        dual = _dual(tmp_path, golden=golden)
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert result.startswith("INSERTED")

    def test_merge_when_consistent_with_existing(self, tmp_path):
        card_id = make_card_id("标准化: 子问题")
        existing_meta = {
            "card_id": card_id, "status": STATUS_STAGING, "hit_count": 3,
            "created_at_ts": (datetime.now(timezone.utc) - timedelta(days=10)).timestamp(),
            "expires_at_ts": (datetime.now(timezone.utc) + timedelta(days=50)).timestamp(),
        }
        staging = FakeStaging(hits={"标准化: 子问题": [
            (FakeDoc("问题: 标准化: 子问题\n适用工况: 工作温度=150°C ~ 300°C\n结论: 旧结论",
                     existing_meta), 0.05)]})
        dual = _dual(tmp_path, staging=staging)
        before = dual.cards.get_card(card_id)
        assert before is None  # 向量里有、SQL 里没有的极端情况：合并仍以 SQL 为准

        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert result.startswith("MERGED")
        assert card_id in result

    def test_merge_updates_ttl_and_citations(self, tmp_path):
        card_id = make_card_id("标准化: 子问题")
        old_expiry = datetime.now(timezone.utc) + timedelta(days=5)
        dual = _dual(tmp_path)
        dual.cards.insert_card(KnowledgeCard(
            card_id=card_id, standardized_query="标准化: 子问题",
            atomic_conclusion="旧结论",
            citations=[CitationSource(source_id="old", domain="old.example.com",
                                      snippet="旧引文")],
            expires_at=old_expiry))
        existing_meta = {
            "card_id": card_id, "status": STATUS_STAGING, "hit_count": 2,
            "created_at_ts": (datetime.now(timezone.utc) - timedelta(days=3)).timestamp(),
            "expires_at_ts": old_expiry.timestamp(),
        }
        dual.staging.hits["标准化: 子问题"] = [
            (FakeDoc("旧卡片文本", existing_meta), 0.05)]

        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert result.startswith("MERGED")
        row = dual.cards.get_card(card_id)
        assert row["status"] == STATUS_STAGING
        # 续期基准 = max(现在, 原到期) + 30 天，原到期只剩 5 天，续不出来过去
        assert datetime.fromisoformat(row["expires_at"]) > datetime.now(timezone.utc) + \
            timedelta(days=config.DUAL_KB_TTL_EXTEND_DAYS - 1)
        domains = {c["domain"] for c in row["citations"]}
        assert "old.example.com" in domains and "src0.example.com" in domains

    def test_fuse_when_conflicting_with_existing(self, tmp_path):
        card_id = make_card_id("标准化: 子问题")
        dual = _dual(tmp_path, extractor=FakeExtractor(consistent=False))
        dual.cards.insert_card(KnowledgeCard(
            card_id=card_id, standardized_query="标准化: 子问题",
            atomic_conclusion="旧结论", citations=_citations(2)))
        existing_meta = {
            "card_id": card_id, "status": STATUS_STAGING, "hit_count": 2,
            "created_at_ts": (datetime.now(timezone.utc) - timedelta(days=3)).timestamp(),
            "expires_at_ts": (datetime.now(timezone.utc) + timedelta(days=30)).timestamp(),
        }
        dual.staging.hits["标准化: 子问题"] = [(FakeDoc("旧卡片文本", existing_meta), 0.05)]

        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert result.startswith("FUSED")
        row = dual.cards.get_card(card_id)
        assert row["status"] == STATUS_CONFLICT_PENDING
        assert dual.staging.cards[card_id]["status"] == STATUS_CONFLICT_PENDING
        pending = dual.cards.pending_conflicts()
        assert len(pending) == 1 and pending[0]["card_id"] == card_id
        # 新卡片不写入
        assert len(dual.staging.cards) == 1

    def test_insert_new_card(self, tmp_path):
        dual = _dual(tmp_path)
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(3),
            {"confidence_score": 0.95, "has_conflict": False},
            run_id="run-1", claim_id="claim-1"))
        assert result.startswith("INSERTED")
        card_id = make_card_id("标准化: 子问题")
        row = dual.cards.get_card(card_id)
        assert row["status"] == STATUS_STAGING
        assert row["origin_run_id"] == "run-1" and row["origin_claim_id"] == "claim-1"
        assert row["independent_source_count"] == 3
        assert card_id in dual.staging.cards
        assert dual.staging.texts[card_id].startswith("问题: 标准化: 子问题")

    def test_extraction_failure_returns_error_not_raise(self, tmp_path):
        class BoomExtractor(FakeExtractor):
            async def ainvoke(self, payload):
                raise RuntimeError("LLM 挂了")

        dual = _dual(tmp_path, extractor=BoomExtractor())
        result = asyncio.run(dual.async_write_back_pipeline(
            "子问题", "结论", _citations(2), {"confidence_score": 0.95,
                                             "has_conflict": False}))
        assert result.startswith("ERROR")


# ---------------------------------------------------------------------------
# 读路径
# ---------------------------------------------------------------------------

class TestReadPath:
    def test_decay_factor_monotonic_and_hit_damped(self):
        d0 = decay_factor(0, 0)
        d30 = decay_factor(30, 0)
        d30_hot = decay_factor(30, 20)
        assert d0 == 1.0
        assert d30 < d0
        assert d30_hot > d30  # 命中越多衰减越慢

    def test_retrieve_with_decay_scores_and_order(self, tmp_path):
        now = datetime.now(timezone.utc)
        golden_hit = (FakeDoc("国标条款", {"document_name": "GB/T 150.3"}), 0.10)
        staging_hit = (FakeDoc("卡片", {
            "card_id": "c1", "status": STATUS_STAGING, "hit_count": 0,
            "created_at_ts": now.timestamp(),
            "expires_at_ts": (now + timedelta(days=30)).timestamp()}), 0.10)
        expired_hit = (FakeDoc("过期卡片", {
            "card_id": "c2", "status": STATUS_STAGING, "hit_count": 5,
            "created_at_ts": (now - timedelta(days=80)).timestamp(),
            "expires_at_ts": (now - timedelta(days=1)).timestamp()}), 0.02)
        dual = _dual(tmp_path,
                     golden=FakeGolden(hits={"q": [golden_hit]}),
                     staging=FakeStaging(hits={"q": [staging_hit, expired_hit]}))
        ranked = asyncio.run(dual.retrieve_with_decay("q", top_k=5))
        # 过期卡片不参与召回
        assert [r["doc"].page_content for r in ranked] == ["国标条款", "卡片"]
        # Golden：相似度 0.9，无衰减；Staging：0.9 × 0.85 × 衰减(<1)
        assert ranked[0]["final_score"] == pytest.approx(0.9, abs=1e-6)
        assert 0.7 < ranked[1]["final_score"] < 0.9 * 0.85 + 1e-9
        assert ranked[0]["tier"] == "TIER_1_GOLDEN"
        assert ranked[1]["tier"] == "TIER_2_STAGING"

    def test_format_tiered_context_labels(self):
        items = [
            {"tier": "TIER_1_GOLDEN", "final_score": 0.91,
             "doc": FakeDoc("国标内容", {"document_name": "GB/T 150.3"})},
            {"tier": "TIER_2_STAGING", "final_score": 0.72,
             "doc": FakeDoc("卡片内容", {"card_id": "abc123"})},
        ]
        text = DualKnowledgeStore.format_tiered_context(items)
        assert "[Tier-1: 核心权威标准库]" in text
        assert "[Tier-2: 历史调研沉淀-待人工复核 | 卡片ID: abc123]" in text
        assert "0.910" in text and "0.720" in text

    def test_staging_candidates_for_search_shape(self, tmp_path):
        now = datetime.now(timezone.utc)
        hit = (FakeDoc("问题: q\n适用工况: x\n结论: y", {
            "card_id": "c9", "status": STATUS_STAGING, "hit_count": 1,
            "created_at_ts": now.timestamp(),
            "expires_at_ts": (now + timedelta(days=10)).timestamp()}), 0.10)
        dual = _dual(tmp_path, staging=FakeStaging(hits={"q": [hit]}))
        out = asyncio.run(dual.staging_candidates_for_search("q", top_k=3))
        assert len(out) == 1
        assert out[0]["url"] == "local://card:c9"
        assert out[0]["source"] == "staging_card"
        assert out[0]["kb_tier"] == "TIER_2_STAGING"
        assert out[0]["card_id"] == "c9"

    def test_extract_domain(self):
        assert extract_domain("https://www.example.com/a/b") == "example.com"
        assert extract_domain("http://SUB.Example.COM/x") == "sub.example.com"
        assert extract_domain("", "arXiv") == "arxiv"


# ---------------------------------------------------------------------------
# SQLite 元数据库
# ---------------------------------------------------------------------------

class TestCardStore:
    def _card(self, card_id="c1", **kw) -> KnowledgeCard:
        defaults = dict(
            card_id=card_id, standardized_query="q", atomic_conclusion="结论",
            citations=_citations(2), confidence_score=0.9)
        defaults.update(kw)
        return KnowledgeCard(**defaults)

    def test_insert_and_get(self, tmp_path):
        store = _store(tmp_path)
        store.insert_card(self._card())
        row = store.get_card("c1")
        assert row["status"] == STATUS_STAGING
        assert len(row["citations"]) == 2

    def test_increment_hits_only_staging(self, tmp_path):
        store = _store(tmp_path)
        store.insert_card(self._card("c1"))
        store.insert_card(self._card("c2", status=STATUS_PROMOTED))
        store.increment_hit_counts(["c1", "c2"])
        assert store.get_card("c1")["hit_count"] == 1
        assert store.get_card("c2")["hit_count"] == 0

    def test_promotion_candidates_thresholds(self, tmp_path):
        store = _store(tmp_path)
        store.insert_card(self._card("hot", hit_count=6))
        store.insert_card(self._card("cold", hit_count=1))
        store.insert_card(self._card("rich", hit_count=6,
                                     citations=_citations(3)))
        store.insert_card(self._card("fused", hit_count=6,
                                     status=STATUS_CONFLICT_PENDING))
        store.log_conflict("fused", "", "冲突")
        candidates = store.promotion_candidates(
            min_hits=config.DUAL_KB_PROMOTE_MIN_HITS,
            min_sources=config.DUAL_KB_PROMOTE_MIN_SOURCES)
        ids = {c["card_id"] for c in candidates}
        assert ids == {"rich"}

    def test_expired_low_hit_only(self, tmp_path):
        store = _store(tmp_path)
        store.insert_card(self._card("stale", hit_count=0,
                                     expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
        store.insert_card(self._card("hot_stale", hit_count=9,
                                     expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
        expired = store.expired_low_hit_cards(config.DUAL_KB_EVICT_MAX_HITS)
        assert [c["card_id"] for c in expired] == ["stale"]

    def test_conflict_resolve_keep_and_discard(self, tmp_path):
        store = _store(tmp_path)
        store.insert_card(self._card("c1"))
        cid = store.log_conflict("c1", "", "数值冲突")
        assert len(store.pending_conflicts()) == 1
        assert store.resolve_conflict(cid, "保留", keep_card=True)
        assert store.get_card("c1")["status"] == STATUS_STAGING
        assert store.pending_conflicts() == []
        cid2 = store.log_conflict("c1", "", "又冲突了")
        store.resolve_conflict(cid2, "废弃", keep_card=False)
        assert store.get_card("c1")["status"] == "DISCARDED"

    def test_mark_promoted_and_expired(self, tmp_path):
        store = _store(tmp_path)
        store.insert_card(self._card("c1"))
        store.insert_card(self._card("c2"))
        assert store.mark_promoted("c1", "张三")
        assert store.get_card("c1")["status"] == STATUS_PROMOTED
        assert store.get_card("c1")["promoted_by"] == "张三"
        assert store.mark_expired("c2")
        assert store.get_card("c2")["status"] == STATUS_EXPIRED

    def test_stats(self, tmp_path):
        store = _store(tmp_path)
        store.insert_card(self._card("c1"))
        store.insert_card(self._card("c2", status=STATUS_PROMOTED))
        stats = store.stats()
        assert stats["cards_by_status"][STATUS_STAGING] == 1
        assert stats["cards_by_status"][STATUS_PROMOTED] == 1
        assert stats["total_cards"] == 2


# ---------------------------------------------------------------------------
# 治理闭环
# ---------------------------------------------------------------------------

class TestGovernance:
    def test_promotion_scan_exports_review_file(self, tmp_path, monkeypatch):
        store = _store(tmp_path)
        store.insert_card(KnowledgeCard(
            card_id="c1", standardized_query="316L 氯离子腐蚀速率",
            atomic_conclusion="…", citations=_citations(3), hit_count=8))
        review_dir = tmp_path / "review"
        monkeypatch.setattr(config, "DUAL_KB_REVIEW_DIR", str(review_dir))
        result = run_promotion_scan(store=store, export=True)
        assert len(result["candidates"]) == 1
        assert os.path.exists(result["review_file"])
        content = open(result["review_file"], encoding="utf-8").read()
        assert "知识卡片晋升审核单" in content
        assert "python scripts/dual_kb_governance.py promote c1" in content

    def test_promote_card_writes_golden_and_removes_staging(self, tmp_path):
        golden = FakeGolden()
        staging = FakeStaging()
        dual = _dual(tmp_path, golden=golden, staging=staging)
        dual.cards.insert_card(KnowledgeCard(
            card_id="c1", standardized_query="q", atomic_conclusion="结论",
            citations=_citations(2)))
        staging.add_card("c1", "文本", {"card_id": "c1", "status": STATUS_STAGING})
        result = dual.promote_card("c1", reviewer="李四")
        assert result["ok"] and result["reviewer"] == "李四"
        assert dual.cards.get_card("c1")["status"] == STATUS_PROMOTED
        assert golden.added and golden.added[0][0] == "c1"
        assert "适用工况" in golden.added[0][1]  # 晋升文本带边界条件
        assert staging.deleted == ["c1"]

    def test_promote_rejects_non_staging(self, tmp_path):
        dual = _dual(tmp_path)
        dual.cards.insert_card(KnowledgeCard(
            card_id="c1", standardized_query="q", atomic_conclusion="结论",
            status=STATUS_PROMOTED))
        result = dual.promote_card("c1", reviewer="李四")
        assert not result["ok"] and "PROMOTED" in result["reason"]

    def test_ttl_eviction_removes_vector_and_archives(self, tmp_path):
        staging = FakeStaging()
        dual = _dual(tmp_path, staging=staging)
        dual.cards.insert_card(KnowledgeCard(
            card_id="stale", standardized_query="q", atomic_conclusion="结论",
            hit_count=0,
            expires_at=datetime.now(timezone.utc) - timedelta(days=2)))
        staging.add_card("stale", "文本", {"card_id": "stale", "status": STATUS_STAGING})
        result = run_ttl_eviction(dual=dual)
        assert result["count"] == 1 and result["evicted"] == ["stale"]
        assert dual.cards.get_card("stale")["status"] == STATUS_EXPIRED
        assert staging.deleted == ["stale"]

    def test_resolve_conflict_keep_restores_staging(self, tmp_path):
        staging = FakeStaging()
        dual = _dual(tmp_path, staging=staging)
        dual.cards.insert_card(KnowledgeCard(
            card_id="c1", standardized_query="q", atomic_conclusion="结论"))
        staging.add_card("c1", "文本", {"card_id": "c1", "status": STATUS_STAGING})
        cid = dual.cards.log_conflict("c1", "", "冲突")
        dual.cards.update_card_status("c1", STATUS_CONFLICT_PENDING)
        result = resolve_conflict(cid, keep=True, note="已核对标准", dual=dual)
        assert result["ok"] and result["resolution"] == "KEEP"
        assert dual.cards.get_card("c1")["status"] == STATUS_STAGING
        assert staging.cards["c1"]["status"] == STATUS_STAGING

    def test_resolve_conflict_discard_removes_vector(self, tmp_path):
        staging = FakeStaging()
        dual = _dual(tmp_path, staging=staging)
        dual.cards.insert_card(KnowledgeCard(
            card_id="c1", standardized_query="q", atomic_conclusion="结论"))
        staging.add_card("c1", "文本", {"card_id": "c1", "status": STATUS_STAGING})
        cid = dual.cards.log_conflict("c1", "", "冲突")
        dual.cards.update_card_status("c1", STATUS_CONFLICT_PENDING)
        result = resolve_conflict(cid, keep=False, note="结论有误", dual=dual)
        assert result["ok"] and result["resolution"] == "DISCARD"
        assert dual.cards.get_card("c1")["status"] == "DISCARDED"
        assert staging.deleted == ["c1"]

    def test_render_review_markdown_lists_thresholds(self):
        text = render_review_markdown([{
            "card_id": "c1", "standardized_query": "q", "atomic_conclusion": "结论",
            "hit_count": 6, "independent_source_count": 3, "confidence_score": 0.9,
            "created_at": "t", "expires_at": "t", "origin_run_id": "r",
            "origin_claim_id": "cl"}])
        assert "promote c1 --reviewer" in text
        assert "候选数量: 1" in text


# ---------------------------------------------------------------------------
# 候选构建与旁路回写
# ---------------------------------------------------------------------------

def _research_state() -> dict:
    return {
        "run_id": "run-1",
        "claims": [
            {"claim_id": "cl1", "text": "316L 在 200°C 氯离子溶液中腐蚀速率低于 0.1mm/a",
             "status": "SUPPORTED", "task_id": "t1", "evidence_ids": ["e1", "e2"]},
            {"claim_id": "cl2", "text": "本地手册条款", "status": "SUPPORTED",
             "task_id": "t1", "evidence_ids": ["e3"]},
            {"claim_id": "cl3", "text": "无证据声明", "status": "SUPPORTED",
             "task_id": "t1", "evidence_ids": []},
            {"claim_id": "cl4", "text": "未支撑声明", "status": "UNSUPPORTED",
             "task_id": "t1", "evidence_ids": ["e1"]},
        ],
        "evidences": [
            {"evidence_id": "e1", "source_id": "s1", "verification_status": "VERIFIED",
             "quote": "逐字引文1"},
            {"evidence_id": "e2", "source_id": "s2", "verification_status": "VERIFIED",
             "quote": "逐字引文2"},
            {"evidence_id": "e3", "source_id": "s3", "verification_status": "VERIFIED",
             "quote": "本地引文"},
        ],
        "sources": [
            {"source_id": "s1", "source_type": "web", "url": "https://a.com/x",
             "provider": "web", "publication_year": "2024"},
            {"source_id": "s2", "source_type": "academic", "url": "https://b.edu/y",
             "provider": "arxiv", "publication_year": "2023"},
            {"source_id": "s3", "source_type": "local_kb", "url": "local://doc.md",
             "provider": "rag", "publication_year": ""},
        ],
        "issues": [
            {"issue_id": "i1", "issue_type": "CONTRADICTORY_EVIDENCE",
             "target_id": "cl2"},
        ],
        "tasks": [{"task_id": "t1", "question": "316L 腐蚀速率"}],
    }


class TestCandidateBuilding:
    def test_candidates_from_state(self):
        candidates = build_candidate_cards(_research_state())
        # cl1 有 2 个外部信源 → 候选；cl2 纯本地 → 无候选；cl3 无证据 → 无；cl4 未支撑 → 无
        assert len(candidates) == 1
        cand = candidates[0]
        assert cand["claim_id"] == "cl1"
        assert cand["sub_query"] == "316L 腐蚀速率"
        assert cand["judge_meta"]["confidence_score"] == 1.0  # 2/2 通过校验
        assert cand["judge_meta"]["has_conflict"] is False
        domains = {c["domain"] for c in cand["raw_citations"]}
        assert domains == {"a.com", "b.edu"}

    def test_conflict_flag_from_issues_and_status(self):
        state = _research_state()
        state["claims"][0]["evidence_ids"] = ["e3"]  # cl1 变纯本地 → 无候选
        state["claims"][1]["evidence_ids"] = ["e1", "e2"]  # cl2 接外部证据
        candidates = build_candidate_cards(state)
        assert len(candidates) == 1
        assert candidates[0]["claim_id"] == "cl2"
        assert candidates[0]["judge_meta"]["has_conflict"] is True

    def test_partial_verification_lowers_confidence(self):
        state = _research_state()
        state["evidences"][1]["verification_status"] = "INVALID"
        candidates = build_candidate_cards(state)
        assert candidates[0]["judge_meta"]["confidence_score"] == 0.5


class TestWriteBackWorker:
    def test_submit_runs_pipeline_in_background(self, tmp_path):
        dual = _dual(tmp_path)
        worker = WriteBackWorker(dual_store=dual, max_workers=2)
        dispatched = worker.submit("run-1", _research_state())
        assert dispatched == 1
        worker.shutdown(wait=True)
        card_id = make_card_id("标准化: 316L 腐蚀速率")
        row = dual.cards.get_card(card_id)
        assert row is not None and row["origin_run_id"] == "run-1"

    def test_disabled_dualkb_submits_nothing(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "DUAL_KB_ENABLED", False)
        worker = WriteBackWorker(dual_store=_dual(tmp_path), max_workers=1)
        assert worker.submit("run-1", _research_state()) == 0

    def test_track_hits_delegates_to_store(self, tmp_path):
        dual = _dual(tmp_path)
        dual.cards.insert_card(KnowledgeCard(
            card_id="c1", standardized_query="q", atomic_conclusion="结论"))
        worker = WriteBackWorker(dual_store=dual, max_workers=1)
        worker.track_hits(["c1"])
        worker.shutdown(wait=True)
        assert dual.cards.get_card("c1")["hit_count"] == 1


# ---------------------------------------------------------------------------
# Badcase 1：工况边界结构化区间硬过滤（防同材料异工况越界误召回）
# ---------------------------------------------------------------------------

class TestBoundaryConditionalGate:
    def test_boundary_auto_normalization_and_units(self):
        # 温度闭区间
        bc_temp = BoundaryCondition(parameter="工作温度", value_range="20°C ~ 80°C")
        assert bc_temp.metric_key == "temperature_c"
        assert bc_temp.min_val == pytest.approx(20.0)
        assert bc_temp.max_val == pytest.approx(80.0)
        assert bc_temp.unit == "°C"

        # 华氏度与压力单位归一化
        bc_f = BoundaryCondition(parameter="温度", value_range="32°F ~ 212°F")
        assert bc_f.min_val == pytest.approx(0.0, abs=1e-4)
        assert bc_f.max_val == pytest.approx(100.0, abs=1e-4)

        bc_p = BoundaryCondition(parameter="设计压力", value_range="200 kPa ~ 1.5 MPa")
        assert bc_p.metric_key == "pressure_mpa"
        assert bc_p.min_val == pytest.approx(0.2)
        assert bc_p.max_val == pytest.approx(1.5)

        # 浓度与单边不等式
        bc_c = BoundaryCondition(parameter="氯离子浓度", value_range="<= 500 mg/L")
        assert bc_c.metric_key == "concentration_ppm"
        assert bc_c.min_val is None
        assert bc_c.max_val == pytest.approx(500.0)

        # 标准号归一化
        bc_std = BoundaryCondition(parameter="遵循标准", value_range="GB/T 150.3-2024")
        assert bc_std.metric_key == "standard_code"
        assert bc_std.standard_code == "GB/T 150.3-2024"

    def test_drop_out_of_range_staging_card_in_read_path(self, tmp_path):
        """Badcase 1 端到端：查 150°C 时，向量高分但仅适用 20~80°C 的卡片必须被硬剔除。"""
        now = datetime.now(timezone.utc)
        card_low_temp = KnowledgeCard(
            card_id="c_low",
            standardized_query="316L 氯离子点蚀倾向",
            atomic_conclusion="在 20~80°C 含氯溶液中点蚀风险低",
            boundary_conditions=[
                BoundaryCondition(parameter="工作温度", value_range="20°C ~ 80°C"),
            ],
            created_at=now,
            expires_at=now + timedelta(days=30),
        )
        card_high_temp = KnowledgeCard(
            card_id="c_high",
            standardized_query="316L 氯离子点蚀倾向",
            atomic_conclusion="在 120~200°C 含氯溶液中易发生快速点蚀与应力腐蚀开裂",
            boundary_conditions=[
                BoundaryCondition(parameter="工作温度", value_range="120°C ~ 200°C"),
            ],
            created_at=now,
            expires_at=now + timedelta(days=30),
        )
        # 故意让越界卡的向量距离更小（相似度 0.95 > 0.85），复现向量误召回 badcase
        staging = FakeStaging(hits={"316L": [
            (FakeDoc(render_card_text(card_low_temp), card_metadata(card_low_temp)), 0.05),
            (FakeDoc(render_card_text(card_high_temp), card_metadata(card_high_temp)), 0.15),
        ]})
        dual = _dual(tmp_path, staging=staging)

        query = "316L 在 150°C 氯离子环境中的点蚀倾向"
        ranked = asyncio.run(dual.retrieve_with_decay(query, top_k=3))
        assert [r["doc"].metadata["card_id"] for r in ranked] == ["c_high"]

        search_out = asyncio.run(dual.staging_candidates_for_search(query, top_k=3))
        assert [item["card_id"] for item in search_out] == ["c_high"]

    def test_cross_unit_pressure_and_standard_version_check(self, tmp_path):
        now = datetime.now(timezone.utc)
        card_p = KnowledgeCard(
            card_id="c_press",
            standardized_query="密封垫片承压能力",
            atomic_conclusion="适用 1.0~2.0 MPa",
            boundary_conditions=[
                BoundaryCondition(parameter="设计压力", value_range="1.0 MPa ~ 2.0 MPa"),
                BoundaryCondition(parameter="遵循标准", value_range="GB/T 150.3-2011"),
            ],
            created_at=now,
            expires_at=now + timedelta(days=30),
        )
        staging = FakeStaging(hits={"密封": [
            (FakeDoc(render_card_text(card_p), card_metadata(card_p)), 0.08),
        ]})
        dual = _dual(tmp_path, staging=staging)

        # 15 bar = 1.5 MPa（在区间内）→ 放行
        ok_res = asyncio.run(dual.staging_candidates_for_search("15 bar 下密封垫片承压", top_k=3))
        assert [r["card_id"] for r in ok_res] == ["c_press"]

        # 50 bar = 5.0 MPa（超区间）→ 拦截
        bad_p = asyncio.run(dual.staging_candidates_for_search("50 bar 下密封垫片承压", top_k=3))
        assert bad_p == []

        # 同族新版本标准 GB/T 150.3-2024 vs 卡片 GB/T 150.3-2011 → 拦截
        bad_std = asyncio.run(
            dual.staging_candidates_for_search("按 GB/T 150.3-2024 校核密封垫片", top_k=3)
        )
        assert bad_std == []

    def test_downgrade_mode_penalizes_and_labels_mismatch(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "DUAL_KB_BOUNDARY_MISMATCH_MODE", "downgrade")
        now = datetime.now(timezone.utc)
        card_low = KnowledgeCard(
            card_id="c_low",
            standardized_query="316L 点蚀",
            atomic_conclusion="低温风险低",
            boundary_conditions=[
                BoundaryCondition(parameter="工作温度", value_range="20°C ~ 80°C"),
            ],
            created_at=now,
            expires_at=now + timedelta(days=30),
        )
        staging = FakeStaging(hits={"316L": [
            (FakeDoc(render_card_text(card_low), card_metadata(card_low)), 0.05),
        ]})
        dual = _dual(tmp_path, staging=staging)

        ranked = asyncio.run(dual.retrieve_with_decay("316L 150°C 点蚀", top_k=3))
        assert len(ranked) == 1
        assert ranked[0]["boundary_mismatch"] is True
        assert "越界" in ranked[0]["boundary_mismatch_reason"]
        # 降权生效：最终得分远低于正常 0.95 * 0.85
        assert ranked[0]["final_score"] < 0.95 * 0.85 * 0.5
        ctx = DualKnowledgeStore.format_tiered_context(ranked)
        assert "[Tier-2-工况越界警告:" in ctx

    def test_query_without_condition_does_not_filter_and_legacy_text_fallback(self, tmp_path):
        now = datetime.now(timezone.utc)
        # 历史旧卡片：metadata 没有 boundary_conditions_json，仅正文带「适用工况」行
        legacy_meta = {
            "card_id": "legacy_1", "status": STATUS_STAGING, "hit_count": 2,
            "created_at_ts": now.timestamp(),
            "expires_at_ts": (now + timedelta(days=30)).timestamp(),
        }
        legacy_doc = FakeDoc(
            "问题: 316L 氯离子点蚀\n适用工况: 工作温度=20°C ~ 80°C\n结论: 风险较低",
            legacy_meta,
        )
        staging = FakeStaging(hits={"316L": [(legacy_doc, 0.05)]})
        dual = _dual(tmp_path, staging=staging)

        # 查询未指定工况 → 不误杀
        no_cond = asyncio.run(dual.staging_candidates_for_search("316L 氯离子点蚀机理", top_k=3))
        assert [r["card_id"] for r in no_cond] == ["legacy_1"]

        # 查询指定 150°C → 通过正文兜底解析识别出越界并拦截
        out_of_range = asyncio.run(dual.staging_candidates_for_search("316L 150°C 氯离子点蚀", top_k=3))
        assert out_of_range == []


# ---------------------------------------------------------------------------
# Badcase 2：信源内容指纹聚类 + 权威加权（防多站转载同源错文穿透 Stage 1）
# ---------------------------------------------------------------------------

class TestSourceFingerprintAndAuthority:
    def test_reject_reprinted_same_content_across_multiple_domains(self, tmp_path):
        """Badcase 2 端到端：同一篇错文被 3 个不同站点转载，必须聚类为 1 个源并拦截。"""
        base_text = (
            "316L不锈钢在200摄氏度高浓度氯离子介质中的年腐蚀速率小于0.01毫米每年，"
            "可以直接替代哈氏合金长期服役无需考虑应力腐蚀开裂风险。"
        )
        reprinted_citations = [
            {
                "source_id": "s1",
                "domain": "tech-a.example.com",
                "snippet": f"来源：化工技术网。{base_text}",
                "published_date": "2024",
            },
            {
                "source_id": "s2",
                "domain": "eng-b.example.com",
                "snippet": f"转载自：材料百科。{base_text}",
                "published_date": "2024",
            },
            {
                "source_id": "s3",
                "domain": "pipe-c.example.com",
                "snippet": base_text.replace("。", "！"),
                "published_date": "2024",
            },
        ]
        ev = evaluate_independent_sources(reprinted_citations)
        assert ev.raw_domain_count == 3
        assert ev.cluster_count == 1
        assert len(ev.duplicate_clusters) == 1
        assert snippet_similarity(
            reprinted_citations[0]["snippet"], reprinted_citations[1]["snippet"]
        ) >= config.DUAL_KB_SOURCE_SIM_THRESHOLD

        extractor = FakeExtractor()
        dual = _dual(tmp_path, extractor=extractor)
        result = asyncio.run(dual.async_write_back_pipeline(
            "316L 200°C 耐蚀性", "错误结论", reprinted_citations,
            {"confidence_score": 0.95, "has_conflict": False},
        ))
        assert result.startswith("REJECTED")
        assert "独立信源不足" in result
        assert "同源多站转载" in result
        # Stage 1 零 LLM 拦截：不得调用提炼模型，也不得落库
        assert extractor.calls == []
        assert dual.staging.cards == {}

    def test_reject_low_trust_reprint_sites_even_when_paraphrased(self, tmp_path):
        """Badcase 2 变体：两个自媒体/文库站洗稿改写绕过指纹，但权威加权分 0.5+0.5=1.0 < 2.0 仍拦截。"""
        paraphrased_low_trust = [
            {
                "source_id": "s1",
                "domain": "blog.csdn.net",
                "snippet": "某博主实测记录表明316L在高温含氯水溶液中可以无限制运行十年以上",
                "published_date": "2024",
            },
            {
                "source_id": "s2",
                "domain": "baijiahao.baidu.com",
                "snippet": "工程经验贴提到普通奥氏体不锈钢耐点蚀能力极强完全满足苛刻化工工况",
                "published_date": "2024",
            },
        ]
        assert classify_source_tier("blog.csdn.net") == "low_trust"
        assert classify_source_tier("baijiahao.baidu.com") == "low_trust"

        ev = evaluate_independent_sources(paraphrased_low_trust)
        assert ev.cluster_count == 2
        assert ev.weighted_score == pytest.approx(1.0)

        dual = _dual(tmp_path)
        result = asyncio.run(dual.async_write_back_pipeline(
            "316L 高温耐蚀性", "存疑结论", paraphrased_low_trust,
            {"confidence_score": 0.95, "has_conflict": False},
        ))
        assert result.startswith("REJECTED")
        assert "信源权威加权分不足" in result
        assert dual.staging.cards == {}

    def test_academic_plus_independent_source_passes_but_reprint_of_paper_fails(self, tmp_path):
        paper_quote = (
            "Experimental measurements show that 316L stainless steel exhibits severe pitting "
            "corrosion above 60°C when chloride concentration exceeds 500 ppm in aqueous media."
        )
        # 场景 A：论文 + 转载同一段论文摘要的自媒体 → 同一内容簇，不能凑成 2 个独立源
        paper_plus_reprint = [
            {
                "source_id": "p1",
                "domain": "arxiv.org",
                "source_type": "academic",
                "snippet": paper_quote,
                "published_date": "2024",
            },
            {
                "source_id": "r1",
                "domain": "blog.csdn.net",
                "source_type": "web",
                "snippet": f"来源：arXiv论文速递。{paper_quote}",
                "published_date": "2024",
            },
        ]
        dual = _dual(tmp_path)
        res_reprint = asyncio.run(dual.async_write_back_pipeline(
            "316L 点蚀临界温度", "大于 60°C 易点蚀", paper_plus_reprint,
            {"confidence_score": 0.95, "has_conflict": False},
        ))
        assert res_reprint.startswith("REJECTED")
        assert "同源多站转载" in res_reprint

        # 场景 B：论文（1.5）+ 独立工程数据站（1.0）且内容独立 → 簇数=2，加权分=2.5 ≥ 2.0 → 放行
        paper_plus_independent = [
            paper_plus_reprint[0],
            {
                "source_id": "w1",
                "domain": "corrosion-handbook.example.org",
                "source_type": "web",
                "snippet": "根据现场换热器失效统计，含氯冷却水温度超过65摄氏度后316L管束点蚀穿孔率显著上升。",
                "published_date": "2023",
            },
        ]
        res_ok = asyncio.run(dual.async_write_back_pipeline(
            "316L 点蚀临界温度", "大于 60°C 易点蚀", paper_plus_independent,
            {"confidence_score": 0.95, "has_conflict": False},
        ))
        assert res_ok.startswith("INSERTED")
        card_id = make_card_id("标准化: 316L 点蚀临界温度")
        row = dual.cards.get_card(card_id)
        assert row["independent_source_count"] == 2

    def test_merge_recomputes_independent_source_count_without_reprint_inflation(self, tmp_path):
        """分支 B 合并信源时：合入同源转载不得虚增 independent_source_count，合入新独立源才递增。"""
        store = _store(tmp_path)
        quote_a = "GB/T 150.3 规定内压圆筒设计壁厚计算需计入腐蚀裕量与钢板厚度负偏差。"
        quote_b = "工程设计手册指出压力容器圆筒壁厚校核必须结合最高工作压力与许用应力。"
        quote_c = "ASME 第八卷第一册给出高温受压壳体焊接接头系数与壁厚校核方法。"
        store.insert_card(KnowledgeCard(
            card_id="c_merge",
            standardized_query="压力容器壁厚计算",
            atomic_conclusion="需计入腐蚀裕量与负偏差",
            citations=[
                CitationSource(source_id="s1", domain="gb688.cn", snippet=quote_a, source_type="official_standard"),
                CitationSource(source_id="s2", domain="eng.example.org", snippet=quote_b, source_type="web"),
            ],
        ))
        assert store.get_card("c_merge")["independent_source_count"] == 2

        # 合并一条不同域名但内容完全抄自 s1 的转载 → 独立信源数必须保持 2（不虚增为 3）
        store.merge_citations_and_extend_ttl(
            "c_merge",
            [CitationSource(source_id="s3_copy", domain="reprint.example.net", snippet=f"来源：标准网。{quote_a}")],
            extra_days=30,
        )
        assert store.get_card("c_merge")["independent_source_count"] == 2

        # 合并一条真正独立的第三方标准文献 → 独立信源数升为 3
        store.merge_citations_and_extend_ttl(
            "c_merge",
            [CitationSource(source_id="s4_real", domain="asme.org", snippet=quote_c, source_type="official_standard")],
            extra_days=30,
        )
        assert store.get_card("c_merge")["independent_source_count"] == 3
