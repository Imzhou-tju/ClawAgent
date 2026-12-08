"""Contextual Retrieval（入库上下文增强前缀）。

在子切片进入向量嵌入与 BM25 分词前，为其前置定位上下文（文档名、章节路径、
父块中的关键工况与标准号约束；可选开启轻量 LLM 摘要，失败自动降级确定性前缀），
解决小领域专业文档切片后丢失前提条件与专有实体上下文的召回漏检问题。
"""

from __future__ import annotations

from typing import Callable, Optional

from .. import config
from ..dualkb.boundary import extract_query_conditions

_CONTEXT_PROMPT = """你正在为专业领域知识库切片生成检索定位前缀（50-80字）。
只输出一行简短中文说明，明确该片段所属文档/章节、核心对象及适用条件（如有标准号或数值范围必须保留），不要输出多余解释。

文档: {doc_name}
章节: {heading}
父块上下文:
{parent_text}

当前子切片:
{child_text}"""


def _deterministic_prefix(doc_name: str, heading: str, parent_text: str) -> str:
    """零成本确定性上下文头：文档名 + 章节路径 + 父块显式工况/标准号。"""
    parts = [f"文档: {doc_name}"]
    if heading and config.RAG_HEADING_CONTEXT:
        parts.append(f"章节: {heading}")

    # 从父块抽取显式标准号/温度/压力/浓度等关键约束，防止子切片丢失前提
    if config.RAG_CONTEXTUAL_RETRIEVAL_ENABLED and parent_text:
        conds = extract_query_conditions(parent_text[:1200])
        if conds:
            tags: list[str] = []
            seen: set[str] = set()
            for c in conds:
                label = c.format_range()
                if label and label not in seen:
                    seen.add(label)
                    tags.append(label)
                if len(tags) >= 4:
                    break
            if tags:
                parts.append(f"关键约束: {', '.join(tags)}")

    return "[" + " | ".join(parts) + "]"


def build_chunk_context_prefix(
    doc_name: str,
    heading: str = "",
    parent_text: str = "",
    child_text: str = "",
    llm_fn: Optional[Callable[[str], str]] = None,
) -> str:
    """构建子切片的 Contextual Retrieval 前置上下文。

    默认走零成本确定性增强；开启 RAG_CONTEXTUAL_LLM_ENABLED 且提供 llm_fn 时
    先尝试 LLM 生成 50-80 字定位说明，任何异常静默降级回确定性前缀。
    """
    base = _deterministic_prefix(doc_name, heading, parent_text)
    if not config.RAG_CONTEXTUAL_RETRIEVAL_ENABLED:
        return base

    if config.RAG_CONTEXTUAL_LLM_ENABLED and llm_fn is not None:
        prompt = _CONTEXT_PROMPT.format(
            doc_name=doc_name,
            heading=heading or "未标注",
            parent_text=(parent_text or "")[:1200],
            child_text=(child_text or "")[:600],
        )
        try:
            summary = str(llm_fn(prompt) or "").strip().replace("\n", " ")
            if summary:
                return f"{base}\n[上下文摘要: {summary[:160]}]"
        except Exception as e:
            print(f"[Contextual] LLM 上下文生成失败，降级确定性前缀: {e}")

    return base
