"""Task 1 TDD 测试：Contextual Retrieval 上下文增强前缀 + 晋升后 BM25 热刷新。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from clawgent.core import config
from clawgent.core.rag.contextual import build_chunk_context_prefix
from clawgent.core.rag.vector_store import SimpleVectorStore


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: dict[str, tuple[str, dict]] = {}

    def add(self, ids, documents, metadatas):
        for i, d, m in zip(ids, documents, metadatas):
            self.docs[i] = (d, dict(m))

    def get(self, ids=None, include=None):
        if ids is not None:
            docs, metas = [], []
            for i in ids:
                if i in self.docs:
                    docs.append(self.docs[i][0])
                    metas.append(self.docs[i][1])
            return {"documents": docs, "metadatas": metas}
        return {
            "documents": [v[0] for v in self.docs.values()],
            "metadatas": [v[1] for v in self.docs.values()],
        }


def _make_offline_vector_store() -> SimpleVectorStore:
    """构造不依赖真实 Chroma / OpenAI 网络的轻量 SimpleVectorStore 实例。"""
    vs = SimpleVectorStore.__new__(SimpleVectorStore)
    vs._parent_store = SimpleNamespace(_collection=_FakeCollection())
    vs.vector_store = SimpleNamespace(_collection=_FakeCollection())
    vs.bm25 = None
    vs.bm25_docs = []
    return vs


class TestContextualRetrievalPrefix:
    def test_deterministic_prefix_includes_doc_heading_and_extracted_constraints(self):
        parent_text = (
            "本节依据 GB/T 150.3-2024 规定 316L 奥氏体不锈钢在 20°C ~ 80°C、"
            "设计压力 <= 2.5 MPa 下的内压圆筒许用应力计算方法。"
        )
        child_text = "当氯离子浓度超过 200 ppm 时，应适当增加腐蚀裕量。"
        prefix = build_chunk_context_prefix(
            doc_name="pressure_vessel_spec.md",
            heading="第3章 设计参数 / 3.2 腐蚀裕量",
            parent_text=parent_text,
            child_text=child_text,
        )
        assert "pressure_vessel_spec.md" in prefix
        assert "3.2 腐蚀裕量" in prefix
        assert "GB/T 150.3-2024" in prefix
        assert "20°C" in prefix or "[20°C, 80°C]" in prefix

    def test_llm_context_callback_used_and_falls_back_on_error(self, monkeypatch):
        monkeypatch.setattr(config, "RAG_CONTEXTUAL_LLM_ENABLED", True)
        prefix = build_chunk_context_prefix(
            doc_name="spec.md",
            heading="3.1 选材",
            parent_text="316L 用于含氯介质",
            child_text="壁厚不小于 6mm",
            llm_fn=lambda _prompt: "该片段说明 316L 含氯介质管道的最小壁厚要求。",
        )
        assert "该片段说明 316L 含氯介质管道的最小壁厚要求" in prefix

        def _boom(_prompt):
            raise RuntimeError("LLM 超时")

        fallback = build_chunk_context_prefix(
            doc_name="spec.md",
            heading="3.1 选材",
            parent_text="依据 GB/T 150.3-2024 选材",
            child_text="壁厚不小于 6mm",
            llm_fn=_boom,
        )
        assert "spec.md" in fallback
        assert "GB/T 150.3-2024" in fallback


class TestBM25HotRefresh:
    def test_append_document_to_bm25_immediately_searchable_without_restart(self):
        vs = _make_offline_vector_store()
        # 先写入一条基础文档
        vs.append_document_to_bm25(
            doc_id="base_1",
            text="碳钢 Q345R 在常温大气环境下的腐蚀速率参考表",
            metadata={"chunk_id": "base_1", "parent_chunk_id": "base_1", "document_name": "base.md"},
        )
        assert vs.bm25_search("NB/T 47014 焊接工艺评定", top_k=3) == []

        # 模拟卡片晋升 Golden 后热刷 BM25
        promoted_text = "问题: NB/T 47014-2023 焊接工艺评定覆盖范围\n适用工况: 遵循标准=NB/T 47014-2023\n结论: 覆盖同组别母材"
        vs._parent_store._collection.add(
            ids=["card_hot_1"],
            documents=[promoted_text],
            metadatas=[{"document_name": "知识卡片:card_hot_1", "raw_text": promoted_text}],
        )
        vs.append_document_to_bm25(
            doc_id="card_hot_1",
            text=promoted_text,
            metadata={
                "chunk_id": "card_hot_1",
                "parent_chunk_id": "card_hot_1",
                "document_name": "知识卡片:card_hot_1",
                "raw_text": promoted_text,
            },
        )
        hits = vs.bm25_search("NB/T 47014 焊接工艺评定", top_k=3)
        assert len(hits) >= 1
        assert hits[0]["chunk_id"] == "card_hot_1"
