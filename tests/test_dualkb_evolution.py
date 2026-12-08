"""Task 2 TDD 测试：双时态版本替代链 / SQLite 1-hop 卡片邻接表 / 加权 RRF / 黄金卡快筛。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from clawgent.core import config
from clawgent.core.dualkb.cards import (
    STATUS_PROMOTED,
    STATUS_STAGING,
    STATUS_SUPERSEDED,
    BoundaryCondition,
    CitationSource,
    KnowledgeCard,
    card_metadata,
    make_card_id,
    render_card_text,
)
from clawgent.core.dualkb.dual_store import DualKnowledgeStore
from clawgent.core.dualkb.store import KnowledgeCardStore


@pytest.fixture(autouse=True)
def _no_audit(monkeypatch):
    monkeypatch.setattr(config, "AUDIT_ENABLED", False)


class _Doc:
    def __init__(self, page_content: str, metadata: dict | None = None):
        self.page_content = page_content
        self.metadata = metadata or {}


class _FakeGolden:
    def __init__(self, hits=None):
        self.hits = hits or {}

    def similarity_search_with_score(self, text: str, k: int):
        for key, hit in self.hits.items():
            if key in text:
                return hit[:k]
        return []

    def add_card_document(self, card_id: str, text: str, metadata: dict) -> bool:
        return True


class _FakeStaging:
    def __init__(self, hits=None):
        self.hits = hits or {}
        self.cards: dict[str, dict] = {}
        self.texts: dict[str, str] = {}

    def similarity_search_with_score(self, text: str, k: int, where: dict | None = None):
        out = []
        for key, hit in self.hits.items():
            if key in text:
                out.extend(hit)
        if where and where.get("status"):
            out = [h for h in out if (h[0].metadata or {}).get("status") == where["status"]]
        return out[:k]

    def add_card(self, card_id: str, text: str, metadata: dict) -> None:
        self.cards[card_id] = dict(metadata)
        self.texts[card_id] = text

    def update_metadata(self, card_id: str, metadata: dict) -> None:
        self.cards.setdefault(card_id, {}).update(metadata)

    def delete_card(self, card_id: str) -> None:
        self.cards.pop(card_id, None)
        self.texts.pop(card_id, None)

    def count(self) -> int:
        return len(self.cards)


class _VersionExtractor:
    def __init__(self, boundary, tags=None, relation="CONFLICT"):
        self._boundary = boundary
        self._tags = tags or ["压力容器", "GB/T 150.3"]
        self._relation = relation

    async def ainvoke(self, payload: dict) -> KnowledgeCard:
        return KnowledgeCard(
            standardized_query=payload["sub_query"],
            atomic_conclusion=payload["verified_answer"],
            domain_tags=list(self._tags),
            boundary_conditions=list(self._boundary),
        )

    async def acheck_consistency(self, existing_text: str, new_conclusion: str) -> bool:
        return self._relation == "CONSISTENT"

    async def acheck_relation(self, existing_text: str, new_conclusion: str) -> str:
        return self._relation


def _cits() -> list[dict]:
    return [
        {"source_id": "s1", "domain": "gb688.cn", "source_type": "official_standard",
         "snippet": "标准正文明确规定了新版圆筒壁厚计算公式与安全系数要求。"},
        {"source_id": "s2", "domain": "asme.org", "source_type": "official_standard",
         "snippet": "国际压力容器规范同样更新了设计应力强度的取值表与适用范围。"},
    ]


class TestBiTemporalSupersession:
    def test_newer_standard_automatically_supersedes_old_card_without_conflict_queue(self, tmp_path):
        store = KnowledgeCardStore(db_path=str(tmp_path / "cards.sqlite3"))
        old_card = KnowledgeCard(
            card_id="old_gb_2011",
            standardized_query="内压圆筒设计壁厚计算公式",
            atomic_conclusion="按 GB/T 150.3-2011 取焊缝系数与许用应力",
            domain_tags=["压力容器", "壁厚计算"],
            boundary_conditions=[
                BoundaryCondition(parameter="遵循标准", value_range="GB/T 150.3-2011"),
            ],
        )
        store.insert_card(old_card)
        staging = _FakeStaging(hits={"内压圆筒设计壁厚计算公式": [
            (_Doc(render_card_text(old_card), card_metadata(old_card)), 0.04),
        ]})
        staging.add_card(old_card.card_id, render_card_text(old_card), card_metadata(old_card))

        extractor = _VersionExtractor(
            boundary=[BoundaryCondition(parameter="遵循标准", value_range="GB/T 150.3-2024")],
            relation="CONFLICT",  # 即便模型保守判冲突，确定性标准年份比对也应识别为版本替代
        )
        dual = DualKnowledgeStore(
            card_store=store, golden=_FakeGolden(), staging=staging, extractor=extractor,
        )

        res = asyncio.run(dual.async_write_back_pipeline(
            "内压圆筒设计壁厚计算公式",
            "按 GB/T 150.3-2024 更新了低温与高温许用应力表",
            _cits(),
            {"confidence_score": 0.95, "has_conflict": False},
        ))
        assert res.startswith("SUPERSEDED")
        # 旧卡置为 SUPERSEDED 且记录 valid_until，不进人工冲突队列
        old_row = store.get_card("old_gb_2011")
        assert old_row["status"] == STATUS_SUPERSEDED
        assert old_row["valid_until"]
        assert staging.cards["old_gb_2011"]["status"] == STATUS_SUPERSEDED
        assert store.pending_conflicts() == []

        # 新卡已入 Staging 且 supersedes_card_id 指向旧卡
        active_cards = store.list_cards(status=STATUS_STAGING)
        assert len(active_cards) == 1
        assert active_cards[0]["supersedes_card_id"] == "old_gb_2011"


class TestCardLinks1Hop:
    def test_insert_auto_links_shared_entity_and_expands_1hop(self, tmp_path):
        store = KnowledgeCardStore(db_path=str(tmp_path / "cards.sqlite3"))
        c1 = KnowledgeCard(
            card_id="c1", standardized_query="316L 氯离子点蚀温度",
            atomic_conclusion="高于 60°C 易点蚀",
            domain_tags=["316L不锈钢", "点蚀"],
            boundary_conditions=[BoundaryCondition(parameter="工作温度", value_range="20°C ~ 80°C")],
        )
        c2 = KnowledgeCard(
            card_id="c2", standardized_query="316L 焊接热影响区敏化",
            atomic_conclusion="450~850°C 易析出碳化铬",
            domain_tags=["316L不锈钢", "焊接工艺"],
            boundary_conditions=[BoundaryCondition(parameter="工作温度", value_range="450°C ~ 850°C")],
        )
        c3 = KnowledgeCard(
            card_id="c3", standardized_query="Q345R 低温冲击功要求",
            atomic_conclusion="-20°C 下冲击功 >= 34J",
            domain_tags=["Q345R碳钢", "低温韧性"],
            boundary_conditions=[BoundaryCondition(parameter="工作温度", value_range="-20°C")],
        )
        store.insert_card(c1)
        store.insert_card(c2)
        store.insert_card(c3)

        linked = store.get_linked_cards(["c1"], limit=5)
        linked_ids = [r["card_id"] for r in linked]
        assert "c2" in linked_ids
        assert "c3" not in linked_ids


class TestWeightedRRFAndFastMatch:
    def test_retrieve_with_weighted_rrf_normalizes_cross_scale_scores(self, tmp_path):
        now = datetime.now(timezone.utc)
        golden_hit = (_Doc("国标主条款", {"document_name": "GB/T 150.3"}), 0.15)
        staging_card = KnowledgeCard(
            card_id="s_ok", standardized_query="316L 150°C 点蚀",
            atomic_conclusion="120~200°C 点蚀风险高",
            boundary_conditions=[BoundaryCondition(parameter="工作温度", value_range="120°C ~ 200°C")],
            created_at=now, expires_at=now + timedelta(days=30),
        )
        staging_hit = (_Doc(render_card_text(staging_card), card_metadata(staging_card)), 0.05)

        dual = DualKnowledgeStore(
            card_store=KnowledgeCardStore(db_path=str(tmp_path / "cards.sqlite3")),
            golden=_FakeGolden(hits={"316L": [golden_hit]}),
            staging=_FakeStaging(hits={"316L": [staging_hit]}),
        )
        ranked = asyncio.run(dual.retrieve_with_weighted_rrf("316L 150°C 点蚀", top_k=3))
        assert len(ranked) == 2
        # 同处 rank=1 时，Golden 权重 1.0 > Staging 权重 0.85*decay，RRF 下 Golden 排第一
        assert ranked[0]["tier"] == "TIER_1_GOLDEN"
        assert ranked[1]["tier"] == "TIER_2_STAGING"
        assert ranked[0]["rrf_score"] > ranked[1]["rrf_score"]

    def test_fast_match_promoted_card_hits_only_when_high_sim_and_boundary_compatible(self, tmp_path):
        now = datetime.now(timezone.utc)
        promoted_low = KnowledgeCard(
            card_id="p_low", standardized_query="316L 点蚀倾向",
            atomic_conclusion="20~80°C 风险低",
            boundary_conditions=[BoundaryCondition(parameter="工作温度", value_range="20°C ~ 80°C")],
            status=STATUS_PROMOTED, created_at=now,
        )
        promoted_high = KnowledgeCard(
            card_id="p_high", standardized_query="316L 点蚀倾向",
            atomic_conclusion="120~200°C 易点蚀",
            boundary_conditions=[BoundaryCondition(parameter="工作温度", value_range="120°C ~ 200°C")],
            status=STATUS_PROMOTED, created_at=now,
        )
        meta_low = dict(card_metadata(promoted_low), promoted_from_staging=True)
        meta_high = dict(card_metadata(promoted_high), promoted_from_staging=True)
        golden = _FakeGolden(hits={"316L": [
            (_Doc(render_card_text(promoted_low), meta_low), 0.02),   # 相似度 0.98 但工况越界
            (_Doc(render_card_text(promoted_high), meta_high), 0.04), # 相似度 0.96 且工况匹配
        ]})
        dual = DualKnowledgeStore(
            card_store=KnowledgeCardStore(db_path=str(tmp_path / "cards.sqlite3")),
            golden=golden, staging=_FakeStaging(),
        )
        hit = asyncio.run(dual.fast_match_promoted_card("316L 150°C 点蚀倾向"))
        assert hit is not None
        assert hit["card_id"] == "p_high"
        assert hit["similarity"] == pytest.approx(0.96)
