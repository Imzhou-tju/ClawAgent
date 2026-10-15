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
from clawgent.core.dualkb.cards import (
    STATUS_CONFLICT_PENDING,
    STATUS_EXPIRED,
    STATUS_PROMOTED,
    STATUS_STAGING,
    BoundaryCondition,
    CitationSource,
    KnowledgeCard,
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
