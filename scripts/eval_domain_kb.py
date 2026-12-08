"""小领域对抗黄金集离线评测与阈值标定脚本。

用法：
    python scripts/eval_domain_kb.py

覆盖 4 项硬指标（全离线、零 API Key、可复现）：
1. 工况边界硬过滤：越界误召回率（FPR）与兼容召回率；
2. 信源指纹聚类 + 权威加权：多站转载/洗稿拦截率与真实多源误杀率；
3. 双时态版本替代：同族新旧标准自动识别准确率；
4. Contextual Retrieval + BM25：对比裸切片基线与上下文增强切片的 Recall@5。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from clawgent.core import config
from clawgent.core.dualkb.boundary import (
    boundaries_from_dicts,
    check_boundary_compatibility,
    extract_query_conditions,
)
from clawgent.core.dualkb.cards import BoundaryCondition, KnowledgeCard
from clawgent.core.dualkb.dual_store import DualKnowledgeStore
from clawgent.core.dualkb.source_dedup import evaluate_independent_sources
from clawgent.core.rag.contextual import build_chunk_context_prefix
from clawgent.core.rag.vector_store import SimpleVectorStore

DEFAULT_GOLDEN_PATH = PROJECT_ROOT / "tests" / "eval" / "domain_adversarial_golden.json"


class _FakeCol:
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
        return {"documents": [], "metadatas": []}


def _make_bm25_store() -> SimpleVectorStore:
    vs = SimpleVectorStore.__new__(SimpleVectorStore)
    vs._parent_store = SimpleNamespace(_collection=_FakeCol())
    vs.vector_store = SimpleNamespace(_collection=_FakeCol())
    vs.bm25 = None
    vs.bm25_docs = []
    return vs


def run_domain_evaluation(golden_path: Path | str = DEFAULT_GOLDEN_PATH) -> dict:
    """运行 30 条小领域对抗黄金集评测并返回结构化指标字典。"""
    data = json.loads(Path(golden_path).read_text(encoding="utf-8"))

    # 1. 工况边界硬过滤
    neg_total = neg_fp = pos_total = pos_tp = 0
    for case in data["boundary_cases"]:
        q_conds = extract_query_conditions(case["query"])
        c_conds = boundaries_from_dicts(case["card_boundaries"])
        compatible = check_boundary_compatibility(q_conds, c_conds).compatible
        if case["expected_compatible"]:
            pos_total += 1
            if compatible:
                pos_tp += 1
        else:
            neg_total += 1
            if compatible:
                neg_fp += 1

    # 2. 信源指纹聚类 + 权威加权
    poison_total = poison_blocked = valid_total = valid_rejected = 0
    for case in data["reprint_cases"]:
        ev = evaluate_independent_sources(case["citations"])
        passed = (
            ev.cluster_count >= config.DUAL_KB_MIN_INDEPENDENT_SOURCES
            and ev.weighted_score >= config.DUAL_KB_MIN_WEIGHTED_SOURCES
        )
        if case["expected_pass"]:
            valid_total += 1
            if not passed:
                valid_rejected += 1
        else:
            poison_total += 1
            if not passed:
                poison_blocked += 1

    # 3. 双时态版本替代探测
    sup_total = sup_correct = 0
    for case in data["supersession_cases"]:
        sup_total += 1
        new_card = KnowledgeCard(
            standardized_query="q",
            atomic_conclusion="c",
            boundary_conditions=[BoundaryCondition(**b) for b in case["new_boundaries"]],
        )
        detected = DualKnowledgeStore._detect_standard_supersession(
            case["existing_text"], new_card
        )
        if detected == case["expected_superseded"]:
            sup_correct += 1

    # 4. Contextual Retrieval + BM25 vs 裸切片基线（Recall@5）
    raw_vs = _make_bm25_store()
    ctx_vs = _make_bm25_store()
    cx_cases = data["contextual_bm25_cases"]
    # 注入干扰切片以模拟真实多文档语料
    distractors = [
        ("dist_1", "一般碳钢管道支吊架间距安装施工要求与外观检查标准"),
        ("dist_2", "化工厂区消防水泵房设计流量与供水压力通用规定"),
        ("dist_3", "离心压缩机润滑油站过滤精度与报警联锁值设定指南"),
        ("dist_4", "换热器管板胀接与强度焊密封检测工艺说明"),
        ("dist_5", "安全阀整定压力校验周期及排放背压核算方法"),
    ]
    for did, dtext in distractors:
        raw_vs.append_document_to_bm25(did, dtext, {"chunk_id": did, "parent_chunk_id": did})
        ctx_vs.append_document_to_bm25(did, dtext, {"chunk_id": did, "parent_chunk_id": did})

    for case in cx_cases:
        cid = case["id"]
        meta = {"chunk_id": cid, "parent_chunk_id": cid, "document_name": case["doc_name"]}
        raw_vs.append_document_to_bm25(cid, case["child_text"], meta)
        prefix = build_chunk_context_prefix(
            doc_name=case["doc_name"],
            heading=case["heading"],
            parent_text=case["parent_text"],
            child_text=case["child_text"],
        )
        ctx_vs.append_document_to_bm25(cid, f"{prefix}\n{case['child_text']}", meta)

    raw_hits = 0
    ctx_hits = 0
    for case in cx_cases:
        cid = case["id"]
        if any(h["chunk_id"] == cid for h in raw_vs.bm25_search(case["query"], top_k=5)):
            raw_hits += 1
        if any(h["chunk_id"] == cid for h in ctx_vs.bm25_search(case["query"], top_k=5)):
            ctx_hits += 1

    return {
        "boundary": {
            "total": neg_total + pos_total,
            "false_positive_rate": round(neg_fp / max(1, neg_total), 4),
            "compatible_recall": round(pos_tp / max(1, pos_total), 4),
        },
        "source_dedup": {
            "total": poison_total + valid_total,
            "poison_block_rate": round(poison_blocked / max(1, poison_total), 4),
            "false_reject_rate": round(valid_rejected / max(1, valid_total), 4),
        },
        "supersession": {
            "total": sup_total,
            "accuracy": round(sup_correct / max(1, sup_total), 4),
        },
        "contextual_bm25": {
            "total": len(cx_cases),
            "raw_recall_at_5": round(raw_hits / max(1, len(cx_cases)), 4),
            "contextual_recall_at_5": round(ctx_hits / max(1, len(cx_cases)), 4),
        },
    }


def sweep_source_thresholds(golden_path: Path | str = DEFAULT_GOLDEN_PATH) -> dict:
    """对 Stage 1 文本指纹相似度阈值做网格扫描，输出最优标定区间。"""
    data = json.loads(Path(golden_path).read_text(encoding="utf-8"))
    cases = data["reprint_cases"]
    grid: list[dict] = []
    for sim_th in (0.55, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90):
        tp = fp = fn = 0
        for case in cases:
            ev = evaluate_independent_sources(case["citations"], sim_threshold=sim_th)
            pred_poison = not (
                ev.cluster_count >= config.DUAL_KB_MIN_INDEPENDENT_SOURCES
                and ev.weighted_score >= config.DUAL_KB_MIN_WEIGHTED_SOURCES
            )
            is_poison = not case["expected_pass"]
            if pred_poison and is_poison:
                tp += 1
            elif pred_poison and not is_poison:
                fp += 1
            elif not pred_poison and is_poison:
                fn += 1
        precision = tp / max(1, tp + fp)
        recall = tp / max(1, tp + fn)
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        grid.append({
            "sim_threshold": sim_th,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
        })

    # 优先选 F1 最高且贴近中间稳健区（0.75）的阈值
    best = max(grid, key=lambda r: (r["f1"], -abs(r["sim_threshold"] - 0.75)))
    return {"grid": grid, "best": best}


if __name__ == "__main__":
    rep = run_domain_evaluation()
    sw = sweep_source_thresholds()
    print(json.dumps({"evaluation": rep, "threshold_sweep": sw}, ensure_ascii=False, indent=2))
