"""Task 3 TDD 门禁测试：小领域 30 条对抗黄金集评测与阈值扫描标定。"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.eval_domain_kb import run_domain_evaluation, sweep_source_thresholds

GOLDEN_PATH = Path(__file__).parent / "eval" / "domain_adversarial_golden.json"


class TestDomainAdversarialEval:
    def test_golden_dataset_has_30_balanced_adversarial_cases(self):
        assert GOLDEN_PATH.exists(), "缺少小领域对抗黄金集文件"
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        total = (
            len(data["boundary_cases"])
            + len(data["reprint_cases"])
            + len(data["supersession_cases"])
            + len(data["contextual_bm25_cases"])
        )
        assert total == 30
        assert len(data["boundary_cases"]) == 10
        assert len(data["reprint_cases"]) == 10
        assert len(data["supersession_cases"]) == 5
        assert len(data["contextual_bm25_cases"]) == 5

    def test_all_four_core_metrics_meet_production_thresholds(self):
        report = run_domain_evaluation(GOLDEN_PATH)
        # 1. 工况越界误召回率与兼容召回率
        assert report["boundary"]["false_positive_rate"] <= 0.05
        assert report["boundary"]["compatible_recall"] >= 0.95
        # 2. 多站转载/自媒体洗稿拦截率与真实多源误杀率
        assert report["source_dedup"]["poison_block_rate"] >= 0.95
        assert report["source_dedup"]["false_reject_rate"] <= 0.05
        # 3. 双时态版本替代识别准确率
        assert report["supersession"]["accuracy"] >= 0.95
        # 4. Contextual Retrieval + BM25 Recall@5 优于裸切片基线
        assert report["contextual_bm25"]["contextual_recall_at_5"] >= 0.95
        assert (
            report["contextual_bm25"]["contextual_recall_at_5"]
            >= report["contextual_bm25"]["raw_recall_at_5"]
        )

    def test_threshold_sweep_returns_calibrated_best_params(self):
        sweep = sweep_source_thresholds(GOLDEN_PATH)
        assert sweep["grid"]
        best = sweep["best"]
        assert 0.5 <= best["sim_threshold"] <= 0.95
        assert best["f1"] >= 0.95
