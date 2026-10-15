"""RAG 坏例回归套件。

与 test_rag_iterative.py 的分工：
- test_rag_iterative.py 锁「多跳循环的控制流」（决策解析 / 六条终止路径 / 去重）。
- 本文件锁「线上真实踩到的坏例」——每一条都对应 service.py 里的一处兜底逻辑，
  任何一条被删掉都会有一个测试变成红的。

坏例清单（见 docs/analysis/RAG-测试与坏例-面试口径.md）：
  BC-01 结构化输出不合规   → 模型返回散文 / 非 JSON
  BC-02 Self-RAG 过度过滤  → LLM 判所有片段都不相关
  BC-03 critique 调用整体失败 → 重试耗尽且无升级模型
  BC-04 查询漂移           → CRAG 改写后的漂移防护
  BC-05 具体查询被盲目扩写 → 策略评估失败时的默认行为
  BC-06 reranker 服务不可用 → 静默降级必须可见
  BC-07 父块回溯失败       → 分层索引取父块异常

加载方式：本机未装 langchain / chromadb / jieba / rank_bm25，
故沿用 test_plan_gate.py 的惯例——先在 sys.modules 里塞假的轻量模块，
再用 importlib 直接加载 service.py / vector_store.py，绕过 __init__.py。
被替换的只有「第三方库」，跑的业务代码是真实的。
"""

import importlib.util
import os
import re
import sys
import tempfile
import unittest
from types import ModuleType

# ---------------------------------------------------------------------------
# 伪造第三方依赖（只有确实缺的那几个）
# ---------------------------------------------------------------------------


class _ScriptedChain:
    def __init__(self, llm):
        self._llm = llm

    def invoke(self, payload):
        return self._llm.next_text()

    def __or__(self, _other):
        return self


class _ScriptedLLM:
    """脚本化的假模型：依次吐出 outputs，或用 exc 抛异常模拟调用失败。"""

    def __init__(self, outputs=None, exc=None):
        self.outputs = list(outputs or [])
        self.exc = exc
        self.calls = 0

    def next_text(self):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        if not self.outputs:
            return ""
        return self.outputs[min(self.calls - 1, len(self.outputs) - 1)]

    def __or__(self, _other):
        return _ScriptedChain(self)

    def __ror__(self, _other):
        return _ScriptedChain(self)


class _FakePrompt:
    def __or__(self, llm):
        return _ScriptedChain(llm)


class _FakeDocument:
    def __init__(self, page_content="", metadata=None):
        self.page_content = page_content
        self.metadata = metadata or {}


def _mod(name, **attrs):
    m = ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


class _RerankerDown(Exception):
    pass


def _always_down(*_a, **_kw):
    raise _RerankerDown("reranker 服务 502")


_mod("langchain_openai",
     ChatOpenAI=lambda **_kw: _ScriptedLLM(),
     OpenAIEmbeddings=lambda **_kw: object())
_mod("langchain_core")
_mod("langchain_core.documents", Document=_FakeDocument)
_mod("langchain_core.prompts",
     ChatPromptTemplate=type("ChatPromptTemplate", (), {
         "from_template": staticmethod(lambda *_a, **_kw: _FakePrompt())}))
_mod("langchain_core.output_parsers", StrOutputParser=lambda *_a: object())
_mod("langchain_chroma", Chroma=lambda **_kw: object())
_mod("jieba", cut=lambda s: list(s))
_mod("rank_bm25", BM25Okapi=lambda *a, **kw: object())
_mod("requests", post=_always_down)

# ---------------------------------------------------------------------------
# 构造假包树并加载真实模块
# ---------------------------------------------------------------------------

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.join(_HERE, "..")
_CORE = os.path.join(_ROOT, "clawgent", "core")
_RAG = os.path.join(_CORE, "rag")


def _load(name, path, parent=None):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    if parent is not None:
        setattr(parent, name.rsplit(".", 1)[-1], mod)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_clawgent = ModuleType("clawgent")
_clawgent.__path__ = [os.path.join(_ROOT, "clawgent")]
sys.modules["clawgent"] = _clawgent
_core = ModuleType("clawgent.core")
_core.__path__ = [_CORE]
sys.modules["clawgent.core"] = _core
_clawgent.core = _core
_pkg = ModuleType("clawgent.core.rag")
_pkg.__path__ = [_RAG]
sys.modules["clawgent.core.rag"] = _pkg
_core.rag = _pkg

config = _load("clawgent.core.config", os.path.join(_CORE, "config.py"), _core)
_load("clawgent.core.audit", os.path.join(_CORE, "audit.py"), _core)

# 捕获审计事件，用于验证「降级必须可见」。
# 注意：只替换本文件加载出来的这两个模块对象的属性，不去改全局 audit.emit
# （audit 模块是共享的，别的测试文件也会加载它，改全局会互相冲掉）。
# reliability._audit 是运行时动态取值的，所以也必须在本文件的 reliability 对象上换掉。
reliability = _load("clawgent.core.rag.reliability",
                    os.path.join(_RAG, "reliability.py"), _pkg)
_load("clawgent.core.rag.text_utils", os.path.join(_RAG, "text_utils.py"), _pkg)
_decision = _load("clawgent.core.rag.retrieval_decision",
                  os.path.join(_RAG, "retrieval_decision.py"), _pkg)
vector_store_mod = _load("clawgent.core.rag.vector_store",
                         os.path.join(_RAG, "vector_store.py"), _pkg)
service_mod = _load("clawgent.core.rag.service",
                    os.path.join(_RAG, "service.py"), _pkg)

EVENTS = []


def _spy(event_type, **kw):
    EVENTS.append((event_type, kw))


reliability._audit = _spy
service_mod.emit = _spy

KnowledgeBaseService = service_mod.KnowledgeBaseService
SimpleVectorStore = vector_store_mod.SimpleVectorStore
CircuitBreaker = reliability.CircuitBreaker
DeadLetterQueue = reliability.DeadLetterQueue
RetrievalDecision = _decision.RetrievalDecision
STOP_SUFFICIENT = _decision.STOP_SUFFICIENT


def _docs(n=4, prefix="c"):
    return [{"chunk_id": f"{prefix}{i}", "document_name": "制度.txt",
             "text": f"第{i}条 正文内容"} for i in range(n)]


def _svc(llm_outputs=None, exc=None):
    """构造一个不走 __init__ 的服务实例：真实业务代码 + 假模型 + 临时死信库。"""
    svc = object.__new__(KnowledgeBaseService)
    llm = _ScriptedLLM(llm_outputs, exc)
    svc.llm = llm
    svc.llm_json = llm
    svc.llm_escalation = None
    svc.llm_escalation_text = None
    svc.synonyms = {}
    svc._cb_assess = CircuitBreaker("assess", failure_threshold=3)
    svc._cb_critique = CircuitBreaker("critique", failure_threshold=3)
    svc._cb_crag = CircuitBreaker("crag", failure_threshold=3)
    tmp = tempfile.mkdtemp(prefix="rag-badcase-")
    svc._dlq = DeadLetterQueue(db_path=os.path.join(tmp, "dlq.sqlite"),
                               retry_fn=None)  # retry_fn=None 不起后台线程
    return svc


class TestBC01StructOutput(unittest.TestCase):
    """BC-01：模型不按格式输出 JSON（返回散文 / 前言后语）。"""

    def test_prose_output_stops_loop_instead_of_crashing(self):
        # 模型整段前言后语，re.search 取不到 {...} → 走 retry → 耗尽 → 降级 STOP
        svc = _svc(["我觉得证据已经足够了，就到这里吧。"])
        d = svc._reason_next("原始问题", {
            "intermediate_findings": ["结论A"], "sub_questions_asked": ["原始问题"]})
        self.assertEqual(d.action, "STOP")
        self.assertEqual(d.stop_reason, STOP_SUFFICIENT)  # 而不是把散文当 CONTINUE
        self.assertEqual(d.next_query, "")

    def test_json_wrapped_in_prose_is_still_extracted(self):
        # 带前后缀的 JSON 要能被抽出，而不是判成失败
        svc = _svc(['好的，我的判断如下：\n{"action": "CONTINUE", "gap": "缺原理",'
                    ' "next_query": "X 的原理"}\n希望有帮助。'])
        d = svc._reason_next("原始问题", {"intermediate_findings": [],
                                         "sub_questions_asked": []})
        self.assertEqual(d.action, "CONTINUE")
        self.assertEqual(d.next_query, "X 的原理")


class TestBC02SelfRagOverFilter(unittest.TestCase):
    """BC-02：Self-RAG 把片段全判成不相关，直接返回空列表会让模型凭空编答案。"""

    def test_all_irrelevant_keeps_top_two(self):
        docs = _docs(5)
        svc = _svc(['[{"index":0,"relevant":false},{"index":1,"relevant":false},'
                    '{"index":2,"relevant":false},{"index":3,"relevant":false},'
                    '{"index":4,"relevant":false}]'])
        out = svc._critique_docs("怎么报销", docs)
        self.assertTrue(out, "过滤后不能返回空列表")
        self.assertEqual(len(out), 2)  # 保留 top2 作最后防线
        self.assertEqual([d["chunk_id"] for d in out], ["c0", "c1"])

    def test_all_relevant_keeps_everything(self):
        docs = _docs(3)
        svc = _svc(['[{"index":0,"relevant":true},{"index":1,"relevant":true},'
                    '{"index":2,"relevant":true}]'])
        self.assertEqual(len(svc._critique_docs("怎么报销", docs)), 3)


class TestBC03CritiqueCallFailed(unittest.TestCase):
    """BC-03：critique 这次调用彻底失败（重试耗尽、无升级模型）——宁可不筛，也不能断供。"""

    def test_returns_unfiltered_original(self):
        docs = _docs(4)
        svc = _svc(exc=RuntimeError("模型服务 500"))
        out = svc._critique_docs("怎么报销", docs)
        self.assertEqual(len(out), 4)  # fallback=None → 返回原始列表
        self.assertEqual([d["chunk_id"] for d in out], [d["chunk_id"] for d in docs])

    def test_failure_is_enqueued_and_audited(self):
        EVENTS.clear()
        svc = _svc(exc=RuntimeError("模型服务 500"))
        svc._critique_docs("怎么报销", _docs(3))
        self.assertTrue(svc._dlq.summary().get("pending", 0) >= 1, "失败要进死信队列")
        self.assertTrue(any(e == "fallback" for e, _ in EVENTS), "降级要发审计事件")


class TestBC04QueryDrift(unittest.TestCase):
    """BC-04：CRAG 改写补检索时，必须仍用「原始 query」做精排，且只补一轮。"""

    def test_rewrite_retrieves_but_reranks_with_original_query(self):
        calls = {"search": [], "rerank": []}

        def fake_search(query, top_k=None):
            calls["search"].append(query)
            # 每轮换一批新 chunk_id，确保第二轮有「新增」可拼
            return [{"chunk_id": f"r{len(calls['search'])}-{i}",
                     "document_name": "制度.txt", "text": "正文"}
                    for i in range(3)]

        def fake_rerank(query, documents):
            calls["rerank"].append(query)
            for i, d in enumerate(documents):
                d["rerank_score"] = 1.0 - i * 0.1
            return documents

        svc = _svc()
        svc.search = fake_search
        svc.rerank = fake_rerank
        svc._critique_docs = lambda q, docs: docs
        svc._crag_gate = lambda q, docs: {
            "sufficient": False, "rewrite_query": "差旅费报销标准上限规定"}

        EVENTS.clear()
        out = svc.search_agentic("怎么报销", top_k=3)

        self.assertEqual(calls["search"], ["怎么报销", "差旅费报销标准上限规定"])
        # 精排两次都用原始 query —— 这是防漂移的关键，改写只用于扩召回
        self.assertEqual(calls["rerank"], ["怎么报销", "怎么报销"])
        self.assertEqual(len(calls["search"]), 2, "最多补检索一轮，不能无限改写")
        self.assertTrue(len(out) >= 3)
        it = [kw.get("metadata", {}) for e, kw in EVENTS if e == "rag_iteration"]
        self.assertTrue(it and it[-1].get("query_rewrite") == "差旅费报销标准上限规定")

    def test_sufficient_gate_skips_rewrite(self):
        calls = {"search": []}

        def fake_search(query, top_k=None):
            calls["search"].append(query)
            return _docs(3)

        svc = _svc()
        svc.search = fake_search
        svc.rerank = lambda q, docs: docs
        svc._critique_docs = lambda q, docs: docs
        svc._crag_gate = lambda q, docs: {"sufficient": True, "rewrite_query": None}
        svc.search_agentic("怎么报销", top_k=3)
        self.assertEqual(len(calls["search"]), 1, "判定充分就不该再检索")

    def test_rewrite_none_does_not_fan_out(self):
        calls = {"search": []}

        def fake_search(query, top_k=None):
            calls["search"].append(query)
            return _docs(3)

        svc = _svc()
        svc.search = fake_search
        svc.rerank = lambda q, docs: docs
        svc._critique_docs = lambda q, docs: docs
        # 判不充分但没给改写词 —— 不能拿空串去再检索一次
        svc._crag_gate = lambda q, docs: {"sufficient": False, "rewrite_query": None}
        svc.search_agentic("怎么报销", top_k=3)
        self.assertEqual(len(calls["search"]), 1)


class TestBC05NoBlindExpansion(unittest.TestCase):
    """BC-05：具体查询被无条件扩写反而降分；策略评估失败时绝不能盲目 fan-out。"""

    def test_assess_failure_means_retrieve_with_original_query_only(self):
        calls = {"query": []}

        class FakeStore:
            @staticmethod
            def search(query, top_k=None):
                calls["query"].append(query)
                return [{"chunk_id": "c0", "document_name": "制度.txt",
                         "text": "正文", "score": 0.9}]

            @staticmethod
            def bm25_search(query, top_k=None):
                return []

        svc = _svc(exc=RuntimeError("策略评估失败"))
        svc.store = FakeStore()
        EVENTS.clear()
        svc.search("差旅住宿报销上限是多少")

        self.assertEqual(calls["query"], ["差旅住宿报销上限是多少"])
        rag = [kw.get("metadata", {}) for e, kw in EVENTS if e == "rag_retrieval"]
        self.assertTrue(rag and rag[-1].get("query_count") == 1,
                        "评估失败时必须只用原始 query 检索")

    def test_decompose_adds_subqueries(self):
        seen = []

        class FakeStore:
            @staticmethod
            def search(query, top_k=None):
                seen.append(query)
                return [{"chunk_id": f"c{len(seen)}", "document_name": "d",
                         "text": "t", "score": 0.5}]

            @staticmethod
            def bm25_search(query, top_k=None):
                return []

        svc = _svc(['{"expand": false, "decompose": true,'
                    ' "sub_queries": ["报销流程", "请假流程"]}'])
        svc.store = FakeStore()
        svc.search("报销和请假流程分别是什么")
        self.assertEqual(seen[0], "报销和请假流程分别是什么")
        self.assertIn("报销流程", seen)
        self.assertIn("请假流程", seen)


class TestBC06RerankerDegradation(unittest.TestCase):
    """BC-06：reranker 远程服务不可用时，必须回退并留下可见痕迹（否则线上静默变坏。"""

    def test_falls_back_to_vector_score_and_marks_it(self):
        docs = [{"chunk_id": "c0", "text": "正文", "score": 0.42}]
        svc = _svc()
        EVENTS.clear()
        out = svc.rerank("怎么报销", docs)
        self.assertEqual(out[0]["rerank_status"], "FALLBACK")
        self.assertAlmostEqual(out[0]["rerank_score"], 0.42)
        rer = [kw.get("metadata", {}) for e, kw in EVENTS if e == "rerank"]
        self.assertTrue(rer and rer[-1].get("fallback") is True, "降级必须打到审计里")
        degraded = [kw for e, kw in EVENTS
                    if e == "rerank" and kw.get("status") == "DEGRADED"]
        self.assertTrue(degraded, "降级事件的状态是 DEGRADED，看板上才能筛出来")


class TestBC07ParentFetchFallback(unittest.TestCase):
    """BC-07：两级索引取父块失败时降级返回子切片原文，不能抛异常中断检索。"""

    def test_returns_child_text_when_parent_missing(self):
        class BoomCollection:
            @staticmethod
            def get(**_kw):
                raise RuntimeError("父块集合不可用")

        class BoomStore:
            _collection = BoomCollection()

        store = object.__new__(SimpleVectorStore)
        store._parent_store = BoomStore()
        out = store._fetch_parent("制度.txt::parent_0", "制度.txt", "子切片原文")
        self.assertEqual(out["text"], "子切片原文")
        self.assertEqual(out["chunk_id"], "制度.txt::parent_0")
        self.assertEqual(out["document_name"], "制度.txt")

    def test_uses_parent_raw_text_when_available(self):
        class OkCollection:
            @staticmethod
            def get(**_kw):
                return {"documents": ["带文档名的占位"],
                        "metadatas": [{"document_name": "制度.txt",
                                       "raw_text": "父块完整原文"}]}

        class OkStore:
            _collection = OkCollection()

        store = object.__new__(SimpleVectorStore)
        store._parent_store = OkStore()
        out = store._fetch_parent("制度.txt::parent_0", "制度.txt", "子切片原文")
        self.assertEqual(out["text"], "父块完整原文")


if __name__ == "__main__":
    unittest.main(verbosity=2)
