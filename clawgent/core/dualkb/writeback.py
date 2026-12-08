"""旁路异步回写器：judge 终局派发，绝不阻塞主链路。

设计约束（对应方案「读写解耦与异步旁路」）：

1. 不依赖调用方是否有事件循环。research_tool 用 asyncio.run(graph.ainvoke(...))
   驱动子图，judge 是同步节点；这里用有界线程池 + 每个任务自己 asyncio.run，
   同步/异步调用方式下都能安全派发。
2. 并发有上限（DUAL_KB_MAX_WRITEBACK_WORKERS，默认 2）：多出的提交在队列里
   排队，不会一次拉起几十个回写线程。
3. 墙钟上限（DUAL_KB_WRITEBACK_TIMEOUT，默认 300s）：单个回写任务整体
   wait_for 超时后放弃并记审计，不会挂着线程不退出。
4. 候选卡片构建是确定性计算（从 claims/evidences/sources/issues 推），
   在提交方线程里同步完成，只有 LLM 提炼在后台线程里跑。
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

from .. import config
from .cards import CitationSource
from .dual_store import DualKnowledgeStore, extract_domain, get_dual_store

# claim 的可用状态（与 claim.py 的 SUPPORTED / PARTIALLY_SUPPORTED 对齐，
# 直接写字面量避免 research 包反向依赖 dualkb）
_USABLE_CLAIM_STATUS = ("SUPPORTED", "PARTIALLY_SUPPORTED")
# 触发回写的外部来源类型；staging_card 是双库自身产物，不作为新卡的信源
_EXTERNAL_SOURCE_TYPES = ("web", "academic")


def _domain_of(url: str, provider: str = "") -> str:
    raw = (url or "").strip()
    if raw:
        host = urlparse(raw).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        if host:
            return host
    return (provider or "").strip().lower()


def build_candidate_cards(state: dict) -> list[dict]:
    """从调研 state 推导候选卡片（确定性，无 LLM 调用）。

    每条可用 claim 生成一个候选：
    - 信源取该 claim 证据链上的外部来源（web / academic）；
      纯本地库得出的 claim 不生成候选 —— 那正是 Golden KB 的职责；
    - confidence_score = 该 claim 证据的逐字校验通过率（VERIFIED / 总数），
      不用模型自评（research/state.py 删过启发式打分的同一立场）；
    - has_conflict = claim 被裁决为 CONTRADICTED，或评审问题里有
      CONTRADICTORY_EVIDENCE 指向该 claim。
    """
    claims = state.get("claims", []) or []
    evidences = state.get("evidences", []) or []
    sources = state.get("sources", []) or []
    issues = state.get("issues", []) or []
    tasks = state.get("tasks", []) or []

    ev_by_id = {e.get("evidence_id", ""): e for e in evidences if e.get("evidence_id")}
    src_by_id = {s.get("source_id", ""): s for s in sources if s.get("source_id")}
    question_by_task = {t.get("task_id", ""): t.get("question", "") for t in tasks}

    contradicted: set[str] = set()
    for i in issues:
        if i.get("issue_type") == "CONTRADICTORY_EVIDENCE":
            target = i.get("target_id", "")
            if target:
                contradicted.add(target)

    candidates: list[dict] = []
    for claim in claims:
        if claim.get("status") not in _USABLE_CLAIM_STATUS:
            continue
        claim_id = claim.get("claim_id", "")
        claim_evidences = [ev_by_id[eid] for eid in claim.get("evidence_ids", [])
                           if eid in ev_by_id]
        if not claim_evidences:
            continue

        verified = sum(1 for e in claim_evidences
                       if e.get("verification_status") == "VERIFIED")
        confidence = verified / len(claim_evidences)

        citations: list[CitationSource] = []
        seen_domains: set[str] = set()
        for ev in claim_evidences:
            src = src_by_id.get(ev.get("source_id", ""))
            if not src or src.get("source_type") not in _EXTERNAL_SOURCE_TYPES:
                continue
            domain = _domain_of(src.get("url", ""), src.get("provider", ""))
            if not domain or domain in seen_domains:
                continue
            seen_domains.add(domain)
            citations.append(CitationSource(
                source_id=src.get("source_id", ""),
                domain=domain,
                snippet=(ev.get("quote", "") or "")[:600],
                published_date=src.get("publication_year", "") or None,
                source_type=str(src.get("source_type", "web") or "web"),
            ))
        if not citations:
            continue  # 纯本地证据：Golden KB 的职责，不进动态池

        task_question = question_by_task.get(claim.get("task_id", ""), "")
        candidates.append({
            "sub_query": task_question or claim.get("text", ""),
            "verified_answer": claim.get("text", ""),
            "raw_citations": [c.model_dump() for c in citations],
            "judge_meta": {
                "confidence_score": round(confidence, 4),
                "has_conflict": claim_id in contradicted
                or claim.get("status") == "CONTRADICTED",
            },
            "run_id": str(state.get("run_id", "") or ""),
            "claim_id": claim_id,
        })
    return candidates


class WriteBackWorker:
    """有界并发的旁路回写器。"""

    def __init__(self, dual_store: DualKnowledgeStore | None = None,
                 max_workers: int | None = None):
        self.store = dual_store if dual_store is not None else get_dual_store()
        self._max_workers = max_workers or config.DUAL_KB_MAX_WRITEBACK_WORKERS
        self._executor: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()
        self._submitted = 0

    @property
    def executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers,
                    thread_name_prefix="dualkb-writeback")
            return self._executor

    def submit(self, run_id: str, state: dict) -> int:
        """judge 终局调用：构建候选并派发后台回写。返回派发数。"""
        if not config.DUAL_KB_ENABLED:
            return 0
        try:
            candidates = build_candidate_cards(state)
        except Exception as e:
            print(f"[DualKB] 候选卡片构建失败（跳过回写）: {e}")
            return 0
        for cand in candidates:
            self.executor.submit(self._run_one, cand)
            self._submitted += 1
        return len(candidates)

    def track_hits(self, card_ids: list[str]) -> None:
        """compiler 调用：报告实际引用的卡片命中计数（旁路）。"""
        if not config.DUAL_KB_ENABLED or not card_ids:
            return
        self.executor.submit(self.store.track_hits, card_ids)

    def _run_one(self, candidate: dict) -> None:
        async def _guarded() -> str:
            return await asyncio.wait_for(
                self.store.async_write_back_pipeline(
                    sub_query=candidate["sub_query"],
                    verified_answer=candidate["verified_answer"],
                    raw_citations=candidate["raw_citations"],
                    judge_meta=candidate["judge_meta"],
                    run_id=candidate.get("run_id", ""),
                    claim_id=candidate.get("claim_id", ""),
                ),
                timeout=config.DUAL_KB_WRITEBACK_TIMEOUT,
            )

        try:
            asyncio.run(_guarded())
        except asyncio.TimeoutError:
            print(f"[DualKB] 回写超时（{config.DUAL_KB_WRITEBACK_TIMEOUT}s），放弃: "
                  f"{candidate.get('sub_query', '')[:60]}")
        except Exception as e:
            print(f"[DualKB] 回写任务异常: {e}")

    def shutdown(self, wait: bool = True) -> None:
        with self._lock:
            if self._executor is not None:
                self._executor.shutdown(wait=wait)
                self._executor = None

    @property
    def submitted(self) -> int:
        return self._submitted


_worker: WriteBackWorker | None = None
_worker_lock = threading.Lock()


def get_writeback_worker() -> WriteBackWorker:
    global _worker
    with _worker_lock:
        if _worker is None:
            _worker = WriteBackWorker()
        return _worker
