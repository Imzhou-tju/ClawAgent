"""RAG 数据层体检：把清洗、切片两层的坏处用真实文档量出来，不靠猜。

用法：
    python scripts/rag_probe.py clean     # 清洗层：每种文档类型走一遍真实加载
    python scripts/rag_probe.py chunk     # 切片层：父块分布、是否切断结构
    python scripts/rag_probe.py encoding  # 非 UTF-8 文档会怎样
    python scripts/rag_probe.py all

默认语料是项目 docs/ 目录，可用 --corpus <dir> 换。
"""

import os
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clawgent.core import config  # noqa: E402
from clawgent.core.rag import text_utils  # noqa: E402
from clawgent.core.rag.loader import DocumentLoader, SUPPORTED_EXTENSIONS  # noqa: E402

DEFAULT_CORPUS = "docs"


def corpus_dir():
    if "--corpus" in sys.argv:
        i = sys.argv.index("--corpus")
        return sys.argv[i + 1]
    return DEFAULT_CORPUS


def files():
    p = Path(corpus_dir())
    return sorted(f for f in p.glob("*") if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS)


def line_stats(text):
    lines = [l for l in text.split("\n")]
    non_empty = [l for l in lines if l.strip()]
    short = [l for l in non_empty if len(l.strip()) <= 8]
    # 最长连续短行段：饭桌单元格被拆成一堆单行时会出现很长的短行段
    longest_run = cur = 0
    for l in non_empty:
        cur = cur + 1 if len(l.strip()) <= 8 else 0
        longest_run = max(longest_run, cur)
    return {
        "lines": len(non_empty),
        "short_lines": len(short),
        "short_ratio": len(short) / max(len(non_empty), 1),
        "longest_short_run": longest_run,
    }


def probe_clean():
    print("=" * 78)
    print("清洗层体检：", corpus_dir())
    print("=" * 78)
    loader = DocumentLoader()
    print("%-34s %7s %7s %6s %6s %6s" % ("文档", "原始字节", "加载后字", "行数", "短行占比", "最长短段"))
    print("-" * 78)
    for f in files():
        raw = f.read_text(encoding="utf-8", errors="ignore")
        try:
            loaded = loader.load(str(f))
        except Exception as e:
            print("%-34s 加载失败: %s" % (f.name, e))
            continue
        st = line_stats(loaded)
        print("%-34s %7d %7d %6d %7.0f%% %8d"
              % (f.name[:34], f.stat().st_size, len(loaded), st["lines"],
                 st["short_ratio"] * 100, st["longest_short_run"]))
    print("-" * 78)
    print("短行占比高 = 表格单元格被拆成一堆单行；看这两列就够，下面是几个具体例子。\n")
    return loader


def probe_table_detail(loader):
    """把表格被拆散的样子原样打出来。"""
    target = None
    for f in files():
        n = len([l for l in f.read_text(encoding="utf-8", errors="ignore").split("\n") if l.startswith("|")])
        if n >= 10:
            target = f
            break
    if not target:
        print("语料里没有表格，跳过")
        return
    print("=" * 78)
    print("表格样本的清洗结果：", target.name)
    print("=" * 78)
    raw_lines = target.read_text(encoding="utf-8", errors="ignore").split("\n")
    start = next(i for i, l in enumerate(raw_lines) if l.startswith("|"))
    print("--- 原始 markdown（前 5 行）---")
    for l in raw_lines[start:start + 5]:
        print("   " + l[:100])
    loaded = loader.load(str(target))
    # 找到表格在清洗后文本里的位置：连续出现多个 <5 字的行
    lines = loaded.split("\n")
    hit = None
    for i in range(len(lines) - 12):
        window = lines[i:i + 12]
        if sum(1 for w in window if 0 < len(w.strip()) <= 8) >= 9:
            hit = i
            break
    if hit is None:
        print("清洗后没找到明显的单行表格碎片")
        return
    print("--- 清洗之后的样子（前 14 行）---")
    for l in lines[hit:hit + 14]:
        print("   " + ("%r" % l)[:100])
    print()
    print("一行是一个单元格：表头丢了，同行之间的对应关系也没了。检索的时候问「XX 的取值」，")
    print("命中只能拿到孤立的格子，答不出完整那一行。\n")


def probe_indent(loader):
    """normalize_text 会不会把代码缩进压成空格。"""
    print("=" * 78)
    print("代码缩进：normalize_text 把 2 个以上的空格/制表符合成一个空格")
    print("=" * 78)
    demo = "def f():\n    for i in range(3):\n        print(i)\n"
    out = text_utils.normalize_text(demo)
    print("输入：")
    for l in demo.split("\n"):
        print("   " + repr(l))
    print("输出：")
    for l in out.split("\n"):
        print("   " + repr(l))
    same = out == demo.strip()
    print("\n缩进保住了吗：", "是" if same else "否 —— Python 这类靠缩进的语言代码结构被抹平")

    # 真实文档里的代码块
    for f in files():
        text = f.read_text(encoding="utf-8", errors="ignore")
        blocks = re.findall(r"```[a-zA-Z]*\n(.*?)```", text, re.DOTALL)
        blocks = [b for b in blocks if len(b.strip()) > 60]
        if not blocks:
            continue
        b = max(blocks, key=len)
        loaded = loader.load(str(f))
        # 取代码块里一个有 4 空格缩进的行，看它在加载后是否还在
        indented = [l for l in b.split("\n") if l.startswith("    ") and l.strip()][:3]
        alive = sum(1 for l in indented if l.strip() in loaded)
        print("\n%s：代码块里 %d 行带 4 空格缩进，加载后完整保留 %d 行"
              % (f.name, len(indented), alive))
        if indented and alive < len(indented):
            print("   原行: %r" % indented[0][:70])
            after = [l for l in loaded.split("\n") if l.strip() == indented[0].strip()][:1]
            print("   变后: %r" % (after[0][:70] if after else "(找不到)"))
        break
    print()


def probe_encoding():
    """非 UTF-8 文档：errors='ignore' 会静默丢字符。"""
    print("=" * 78)
    print("编码：read_text 写死了 utf-8 + errors='ignore'")
    print("=" * 78)
    import tempfile
    content = "差旅住宿标准：一线城市每晚不超过600元，二线城市每晚不超过400元。"
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "gbk.txt"
        p.write_bytes(content.encode("gbk"))
        loader = DocumentLoader()
        got = loader.load(str(p))
        raw_len = len(content)
        print("原文 (%d 字): %s" % (raw_len, content))
        print("加载 (%d 字): %s" % (len(got), got))
        lost = raw_len - len(got)
        if lost:
            print("\n丢了 %d 个字（%.0f%%），且没有任何报错或日志。" % (lost, lost / raw_len * 100))
            print("这份文档会带着残缺的文本进库，检索时什么也查不到，还看不出原因。")
    print()


def hierarchy_of(loader, path):
    content = loader.load(str(path))
    return text_utils.chunk_text_hierarchical(
        content,
        parent_size=config.RAG_PARENT_CHUNK_SIZE,
        parent_overlap=config.RAG_PARENT_CHUNK_OVERLAP,
        child_size=config.RAG_CHILD_CHUNK_SIZE,
        child_overlap=config.RAG_CHILD_CHUNK_OVERLAP,
        fallback_sizes=config.RAG_CHUNK_FALLBACK_SIZES,
    )


_HEADING = re.compile(r"^\s{0,3}#{1,6}\s|^\s*[\u4e00-\u9fffA-Za-z0-9 ]{2,30}\n[-=]{2,}$", re.M)


def probe_chunk():
    print("=" * 78)
    print("切片层体检：", corpus_dir())
    print("=" * 78)
    loader = DocumentLoader()
    all_lens = []
    headless = 0
    total = 0
    print("%-34s %6s %6s %6s %6s %6s" % ("文档", "父块数", "中位长", "最短", "最长", "无标题占比"))
    print("-" * 78)
    for f in files():
        try:
            h = hierarchy_of(loader, f)
        except Exception as e:
            print("%-34s 失败: %s" % (f.name, e))
            continue
        lens = [len(x["parent_text"]) for x in h]
        if not lens:
            continue
        all_lens += lens
        no_head = sum(1 for x in h if not _HEADING.match(x["parent_text"]))
        headless += no_head
        total += len(h)
        print("%-34s %6d %6d %6d %6d %8.0f%%"
              % (f.name[:34], len(h), int(statistics.median(lens)),
                 min(lens), max(lens), no_head / len(h) * 100))
    print("-" * 78)
    if not all_lens:
        return
    target = config.RAG_PARENT_CHUNK_SIZE
    print("父块目标长度 %d，实际：中位 %d，均值 %.0f，最短 %d，最长 %d"
          % (target, int(statistics.median(all_lens)), statistics.mean(all_lens),
             min(all_lens), max(all_lens)))
    shortish = sum(1 for l in all_lens if l < target * 0.6)
    print("短于目标 60%% 的父块：%d/%d = %.0f%%" % (shortish, len(all_lens), shortish / len(all_lens) * 100))
    print("开头没有小标题的父块：%d/%d = %.0f%%" % (headless, total, headless / max(total, 1) * 100))
    print("\n两个数字的含义：")
    print("  父块比目标短得多 —— 边界优先空格，遇到大量换行就提前收尾，块大小不齐、信息密度不均")
    print("  开头没有标题     —— 脱离文档的章节结构，单独的父块讲不清自己属于哪一节\n")
    _chunk_case(loader)


def _chunk_case(loader):
    """找一个被切断的事实：数字和它的主语分在两块。"""
    print("=" * 78)
    print("被切断的事实：规则主体和数字分在两个父块")
    print("=" * 78)
    probes = [
        ("DEEP_RESEARCH_README.md", "stagnant_rounds", r"停滞|stall"),
        ("DEEP_RESEARCH_README.md", "MAX_REPAIR_TASKS", r"Repair|修复"),
        ("ARCHITECTURE.md", "40", r"轮|turn"),
        ("LAZY_LOADING_GUIDE.md", "50", r"技能|skills"),
    ]
    for name, marker, ctx_re in probes:
        f = Path(corpus_dir()) / name
        if not f.exists():
            continue
        h = hierarchy_of(loader, f)
        hit = [x for x in h if marker in x["parent_text"]]
        if not hit:
            print("\n[%s] %s 没切进任何父块（整个文档里没有这个串）" % (name, marker))
            continue
        x = hit[0]
        idx = h.index(x)
        text = x["parent_text"]
        pos = text.find(marker)
        print("\n[%s] %s" % (name, marker))
        print("  落在第 %d 个父块，共 %d 块，块长 %d" % (idx, len(h), len(text)))
        print("  上下文: ...%s..." % text[max(0, pos - 60):pos + 60].replace("\n", " / "))
        has_ctx = re.search(ctx_re, text)
        print("  同一块里有解释它的词吗：", "有" if has_ctx else "没有 —— 检索命中后只有孤立数字")
        head = _HEADING.match(text)
        print("  这一块开头有标题吗：", head.group(0).strip()[:40] if head else "没有")
    print()


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "all"
    if cmd in ("clean", "all"):
        loader = probe_clean()
        probe_table_detail(loader)
        probe_indent(loader)
    if cmd in ("encoding", "all"):
        probe_encoding()
    if cmd in ("chunk", "all"):
        probe_chunk()


if __name__ == "__main__":
    main()
