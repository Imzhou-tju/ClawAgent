from __future__ import annotations

import re
from typing import List


def normalize_text(text: str) -> str:
    """清洗文本：统一换行、压缩行内的连续空白，但保留每行的缩进。

    早先这里直接做 `re.sub(r'[ \\t]{2,}', ' ', text)`，会把代码块的缩进连同
    表格对齐一起压成单个空格 —— 缩进敏感的代码（Python/YAML）结构会被抹平。
    现在改成逐行处理：先把行首的空白摘出来原样保留（制表符折成 4 个空格），
    只折叠这一行内部的连续空白。
    """
    text = text.replace('　', ' ')
    text = re.sub(r'\r\n?', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)

    lines = []
    for line in text.split('\n'):
        body = line.lstrip(' \t')
        if not body:
            lines.append('')
            continue
        indent = line[:len(line) - len(body)].replace('\t', '    ')
        lines.append(indent + re.sub(r'[ \t]{2,}', ' ', body))
    return '\n'.join(lines).strip()


def chunk_text(text: str, chunk_size: int = 250, chunk_overlap: int = 50) -> List[str]:
    text = normalize_text(text)
    if len(text) <= chunk_size:
        return [text]

    chunks: List[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + chunk_size)
        chunk = text[start:end]
        if end < len(text):
            last_break = max(chunk.rfind('\n\n'), chunk.rfind('\n'), chunk.rfind('。'), chunk.rfind('. '))
            if last_break > chunk_size // 3:
                end = start + last_break + 1
                chunk = text[start:end]
        chunks.append(chunk.strip())
        if end >= len(text):
            break
        start = max(0, end - chunk_overlap)
    return [c for c in chunks if c]


_HEADING_RE = re.compile(r'^(#{1,6})\s+(.*)$')
_MAX_HEADING_LEVEL = 3   # 只看 1-3 级标题，更深的子标题不单独成节


def split_sections(text: str, max_level: int = _MAX_HEADING_LEVEL) -> list[dict]:
    """按 markdown 标题把文档切成若干节，每节带上自己的标题路径。

    标题行本身保留在节的正文里，所以不会丢字。代码块里的 `#` 不会被误当成标题。
    返回 [{"path": [祖先标题...], "title": str, "text": str}, ...]；
    文档没有标题时返回一整节，path 为空。
    """
    text = normalize_text(text)
    if not text:
        return []

    lines = text.split('\n')
    in_fence = False
    sections: list[dict] = []
    # 标题栈：level -> 标题文字，用栈维护祖先链
    stack: dict[int, str] = {}

    def flush(buf: list[str], path: list[str], title: str):
        body = '\n'.join(buf).strip()
        if body:
            sections.append({"path": list(path), "title": title, "text": body})

    buf: list[str] = []
    cur_path: list[str] = []
    cur_title = ""
    for line in lines:
        if line.lstrip().startswith('```') or line.lstrip().startswith('~~~'):
            in_fence = not in_fence
            buf.append(line)
            continue
        if not in_fence:
            m = _HEADING_RE.match(line)
            if m and len(m.group(1)) <= max_level:
                flush(buf, cur_path, cur_title)
                buf = [line]
                level = len(m.group(1))
                cur_title = m.group(2).strip()
                stack = {k: v for k, v in stack.items() if k < level}
                stack[level] = cur_title
                cur_path = [stack[k] for k in sorted(stack)]
                continue
        buf.append(line)
    flush(buf, cur_path, cur_title)

    if not sections:
        return [{"path": [], "title": "", "text": text}]

    # 标题前的导言：给空 path，合并进第一节之前单独成节
    first = sections[0]
    if not first["path"] and first["text"] and not first["text"].startswith('#'):
        # 导言节保留，后续正常处理
        pass
    return sections


def _pack_sections(sections: list[dict], parent_size: int, parent_overlap: int) -> list[dict]:
    """把节按目标长度拼成父块，并合并过小的尾巴。

    同一个父块不会跨两个不同的标题路径 —— 这是和原来按字符硬切最大的区别。
    返回 [{"heading": str, "text": str}, ...]
    """
    blocks: list[dict] = []
    for sec in sections:
        body = sec["text"]
        heading = " > ".join(sec["path"]) if sec["path"] else ""
        if len(body) <= parent_size:
            blocks.append({"heading": heading, "text": body})
            continue
        for piece in chunk_text(body, chunk_size=parent_size, chunk_overlap=parent_overlap):
            blocks.append({"heading": heading, "text": piece})

    # 合并同一节里被切碎的尾巴，避免大量远小于目标长度的块
    merged: list[dict] = []
    for b in blocks:
        if merged and merged[-1]["heading"] == b["heading"] \
                and len(merged[-1]["text"]) + len(b["text"]) <= parent_size * 1.25:
            merged[-1]["text"] = merged[-1]["text"].rstrip() + "\n" + b["text"].lstrip()
        else:
            merged.append({"heading": b["heading"], "text": b["text"]})
    return [m for m in merged if m["text"].strip()]


def chunk_document(
    text: str,
    parent_size: int = 512,
    parent_overlap: int = 64,
    child_size: int = 128,
    child_overlap: int = 16,
    fallback_sizes: list[int] | None = None,
    structured: bool = True,
) -> list[dict]:
    """父块→子切片两级分层切分。structured=True 时先按 markdown 标题分节再切。

    返回: [{"parent_id": str, "parent_text": str, "heading": str, "children": [str, ...]}, ...]
    """
    if fallback_sizes is None:
        fallback_sizes = [128, 256, 512, 1024]

    text = normalize_text(text)
    if not text:
        return []

    blocks: list[dict] | None = None
    if structured:
        try:
            blocks = _pack_sections(split_sections(text), parent_size, parent_overlap)
        except Exception:
            blocks = None
        if not blocks:
            # 结构化切分拿不到结果时退回按字符硬切，不要让文档进不了库
            blocks = None

    if blocks is None:
        parent_chunks: list[str] = []
        for size in [parent_size] + [s for s in fallback_sizes if s != parent_size]:
            try:
                parent_chunks = chunk_text(text, chunk_size=size, chunk_overlap=parent_overlap)
                if parent_chunks:
                    break
            except Exception:
                continue
        blocks = [{"heading": "", "text": c} for c in parent_chunks]

    result = []
    for p_idx, block in enumerate(blocks):
        parent_id = f"p{p_idx}"
        parent_text = block["text"]
        if not parent_text.strip():
            continue
        children: list[str] = []
        for size in [child_size] + [s for s in fallback_sizes if s != child_size and s < parent_size]:
            try:
                children = chunk_text(parent_text, chunk_size=size, chunk_overlap=child_overlap)
                if children:
                    break
            except Exception:
                continue
        if not children:
            children = [parent_text]
        result.append({
            "parent_id": parent_id,
            "parent_text": parent_text,
            "heading": block.get("heading", ""),
            "children": children,
        })
    return result


def chunk_text_hierarchical(
    text: str,
    parent_size: int = 512,
    parent_overlap: int = 64,
    child_size: int = 128,
    child_overlap: int = 16,
    fallback_sizes: list[int] | None = None,
) -> list[dict]:
    """父块→子切片两级分层切分（按字符硬切，不感知文档结构）。

    保留给只想用老口径的场景；日常入库走 chunk_document(structured=True)。
    """
    if fallback_sizes is None:
        fallback_sizes = [128, 256, 512, 1024]

    text = normalize_text(text)
    if not text:
        return []

    parent_chunks: list[str] = []
    for size in [parent_size] + [s for s in fallback_sizes if s != parent_size]:
        try:
            parent_chunks = chunk_text(text, chunk_size=size, chunk_overlap=parent_overlap)
            if parent_chunks:
                break
        except Exception:
            continue

    if not parent_chunks:
        return []

    result = []
    for p_idx, parent_text in enumerate(parent_chunks):
        parent_id = f"p{p_idx}"
        children: list[str] = []
        for size in [child_size] + [s for s in fallback_sizes if s != child_size and s < parent_size]:
            try:
                children = chunk_text(parent_text, chunk_size=size, chunk_overlap=child_overlap)
                if children:
                    break
            except Exception:
                continue
        if not children:
            children = [parent_text]
        result.append({"parent_id": parent_id, "parent_text": parent_text,
                       "heading": "", "children": children})

    return result
