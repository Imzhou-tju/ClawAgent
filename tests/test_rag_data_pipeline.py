"""数据层坏例回归：清洗、切片这两层的八个坑。

每一个坑都对应 loader.py / text_utils.py 里的一处处理，
把那处处理删掉，对应的测试就会变红。

运行：python tests/test_rag_data_pipeline.py
"""

import re
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent

try:
    from clawgent.core.rag.loader import DocumentLoader, read_text_any
    from clawgent.core.rag.text_utils import (
        chunk_document, normalize_text, split_sections,
    )
except ImportError as e:  # bs4 / markdown 没装时跳过，不阻塞其它测试
    DEP_MISSING = str(e)
    DocumentLoader = None
else:
    DEP_MISSING = ""


@unittest.skipIf(DEP_MISSING, "需要 bs4 / markdown：%s" % DEP_MISSING)
class TestDataPipelineBadcase(unittest.TestCase):

    def setUp(self):
        self.loader = DocumentLoader()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def load_md(self, text, name="t.md"):
        p = Path(self.tmp.name) / name
        p.write_text(text, encoding="utf-8")
        return self.loader.load(str(p))

    # --------------------------------------------------------------
    # 清洗层
    # --------------------------------------------------------------

    def test_dp01_code_indent_is_kept(self):
        """代码缩进不能被压平：原来 normalize_text 把 2 个以上空格合成一个。

        实测改动前项目文档里 140/140 行带缩进的代码行全部丢失缩进。
        """
        out = normalize_text("def f():\n    if x:\n        return 1\n")
        self.assertIn("    if x:", out)
        self.assertIn("        return 1", out)

    def test_dp02_inline_code_stays_on_one_line(self):
        """行内代码不能单独占一行：Planner（nodes.py）不能被拆成三行。"""
        out = self.load_md("Planner（`nodes.py`）负责拆题。\n")
        self.assertIn("Planner（nodes.py）", out.replace("`", ""))
        lines = [l.strip() for l in out.split("\n") if l.strip()]
        self.assertTrue(any("Planner" in l and "nodes.py" in l for l in lines),
                        "行内代码把句子劈断了：%r" % lines)

    def test_dp03_table_row_carries_column_name(self):
        """表格每行要自带列名：单独一行不能只剩孤立的值。

        原来的写法是 markdown → get_text(separator='\\n')，一个单元格一行，
        检索命中只能拿到孤立的值，答不出「判定为 VERIFIED 的条件是什么」。
        """
        md = (
            "| 判定 | 条件 |\n"
            "| --- | --- |\n"
            "| VERIFIED | quote 归一化后完整出现在来源正文中 |\n"
        )
        out = self.load_md(md)
        row = [l for l in out.split("\n") if "VERIFIED" in l]
        self.assertTrue(row, "表格整行都没了：%r" % out)
        self.assertIn("判定", row[0])
        self.assertIn("条件", row[0])
        self.assertIn("quote 归一化后完整出现在来源正文中", row[0])

    def test_dp04_table_separator_row_is_dropped(self):
        """分隔行 `| --- | --- |` 不该出现在正文里。"""
        out = self.load_md("| A | B |\n| --- | --- |\n| 1 | 2 |\n")
        self.assertNotIn("---", out)

    def test_dp05_non_utf8_file_is_readable(self):
        """GBK 文档要能读对，不能静默丢字符。

        原来写死 utf-8 + errors='ignore'，一份 GBK 文档会丢掉大半内容且没有任何提示。
        """
        content = "差旅住宿标准：一线城市每晚不超过600元。"
        p = Path(self.tmp.name) / "gbk.txt"
        p.write_bytes(content.encode("gbk"))
        got = self.loader.load(str(p))
        self.assertIn("差旅住宿标准", got)
        self.assertEqual(len(got), len(content),
                         "丢字了：原始 %d 字，读到 %d 字" % (len(content), len(got)))

    def test_dp06_plain_text_keeps_line_structure(self):
        """txt 走的是另一条路径，别把它的多行内容压成一行。"""
        p = Path(self.tmp.name) / "a.txt"
        p.write_text("第一行\n第二行\n第三行\n", encoding="utf-8")
        out = self.loader.load(str(p))
        self.assertEqual(out.split("\n"), ["第一行", "第二行", "第三行"])

    # --------------------------------------------------------------
    # 切片层
    # --------------------------------------------------------------

    def test_dp07_sections_follow_headings(self):
        """标题要切成不同的节，且每节知道自己的祖先路径。"""
        text = "# 一级\n\n甲内容\n\n## 二级\n\n乙内容\n"
        secs = split_sections(text)
        titles = [s["title"] for s in secs]
        self.assertIn("一级", titles)
        self.assertIn("二级", titles)
        child = next(s for s in secs if s["title"] == "二级")
        self.assertEqual(child["path"], ["一级", "二级"])

    def test_dp08_parent_does_not_span_two_headings(self):
        """一个父块不能同时装两节的内容：不然 Sec A 的题面会命中 Sec B 的正文。"""
        body = "\n".join(["甲内容第 %d 段" % i for i in range(60)])
        text = "# Sec A\n\n" + body + "\n\n# Sec B\n\n" + body.replace("甲", "乙")
        blocks = chunk_document(text, parent_size=200, parent_overlap=0,
                                child_size=100, child_overlap=0, structured=True)
        self.assertGreater(len(blocks), 2)
        for b in blocks:
            self.assertTrue(b["heading"], "父块没有章节路径：%r" % b["parent_text"][:40])
            self.assertFalse("甲内容第" in b["parent_text"] and "乙内容第" in b["parent_text"],
                             "一个父块同时装了两节：%r" % b["parent_text"][:60])

    def test_dp09_small_sections_are_merged(self):
        """同一节里被切碎的尾巴要合并，别留一堆远小于目标长度的块。"""
        text = "# Sec\n\n" + "\n".join(["第 %d 行内容句子" % i for i in range(40)])
        blocks = chunk_document(text, parent_size=120, parent_overlap=0,
                                child_size=60, child_overlap=0, structured=True)
        self.assertGreater(len(blocks), 1)
        mids = [len(b["parent_text"]) for b in blocks]
        # 除了最后一块，其余都不该短于目标的一半
        self.assertTrue(all(m >= 60 for m in mids[:-1]),
                        "留下了过小的块：%r" % mids)

    def test_dp10_heading_is_passed_to_retrieval_text(self):
        """父块要带着章节路径进库，单独一块被召回时也能说清属于哪一节。"""
        text = "# 会话裁剪\n\n超过 40 轮会把历史裁到 10 轮，剩下的部分做摘要。\n"
        blocks = chunk_document(text, structured=True)
        self.assertTrue(blocks)
        self.assertEqual(blocks[0]["heading"], "会话裁剪")

    def test_dp11_document_without_heading_still_chunks(self):
        """没有标题的文档不能因为改了切法就切不出来。"""
        text = "没有任何标题的一段纯文本。" * 30
        blocks = chunk_document(text, parent_size=200, parent_overlap=0, structured=True)
        self.assertTrue(blocks)
        self.assertTrue(all(b["parent_text"].strip() for b in blocks))
        joined = "".join(b["parent_text"] for b in blocks)
        self.assertTrue("纯文本" in joined)

    def test_dp12_fenced_heading_is_not_a_section(self):
        """代码块里的井号注释不能被当成 markdown 标题。"""
        text = "# 真标题\n\n正文\n\n```python\n# 这是注释不是标题\nx = 1\n```\n"
        secs = split_sections(text)
        titles = [s["title"] for s in secs]
        self.assertEqual(titles, ["真标题"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
