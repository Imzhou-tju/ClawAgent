"""信源真实独立性校验：根域名归并 + 内容指纹聚类 + 信源权威加权。

核心机制（借鉴 TrustRAG 聚簇去噪思想，纯确定性、零 LLM 与零新增依赖）：
1. 根域名归并：同域名多条引文只保留最高权威层级与最长摘录的代表记录。
2. 内容指纹聚簇：清洗转载署名头与标点后，按字符 3-gram Jaccard >= 阈值并查集归并，
   同一簇无论被多少域名转载仅计 1 个真实独立信源，且只取簇内最高权重。
3. 信源权威加权：阻断低质自媒体/文库通过洗稿改写绕过指纹后拼凑入库。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .. import config

SOURCE_WEIGHTS: dict[str, float] = {
    "official_standard": 1.5,  # 国标/行标/国际标准发布站
    "academic": 1.5,           # 学术论文库与科研机构
    "vendor_datasheet": 1.2,   # 厂商数据手册/工程白皮书
    "web": 1.0,                # 常规独立技术站点
    "low_trust": 0.5,          # 常见内容聚合/自媒体/文库转载站
}

_STANDARD_DOMAINS = (
    "gb688.cn", "std.samr.gov.cn", "sac.gov.cn", "iso.org", "iec.ch",
    "astm.org", "asme.org", "api.org", "din.de", "cen.eu", "nist.gov",
)
_ACADEMIC_DOMAINS = (
    "arxiv.org", "semanticscholar.org", "pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov",
    "ieeexplore.ieee.org", "sciencedirect.com", "springer.com", "link.springer.com",
    "nature.com", "science.org", "wiley.com", "onlinelibrary.wiley.com",
    "tandfonline.com", "acs.org", "pubs.acs.org", "cnki.net", "wanfangdata.com.cn",
    "researchgate.net", "mdpi.com", "elsevier.com",
)
_ACADEMIC_TLDS = (".edu", ".edu.cn", ".gov", ".gov.cn")
_LOW_TRUST_DOMAINS = (
    "baijiahao.baidu.com", "wenku.baidu.com", "zhidao.baidu.com", "baike.baidu.com",
    "blog.csdn.net", "csdn.net", "zhuanlan.zhihu.com", "zhihu.com",
    "docin.com", "doc88.com", "book118.com", "max.book118.com", "renrendoc.com",
    "jianshu.com", "cnblogs.com", "sohu.com", "163.com", "sina.com.cn",
    "qq.com", "mp.weixin.qq.com", "toutiao.com", "360doc.com", "360doc.cn",
)

# 转载常见署名头与格式噪声
_NOISE_PREFIX_RE = re.compile(
    r"(?:来源|出处|转载自|原标题|作者|编辑|版权声明)[:：][^\n。；;]{0,30}",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_PUNCT_SPACE_RE = re.compile(r"[\s\W_]+", re.UNICODE)


@dataclass(frozen=True)
class SourceIndependenceResult:
    """Stage 1 信源独立性与权威度综合评估结果。"""

    raw_domain_count: int
    cluster_count: int
    weighted_score: float
    duplicate_clusters: tuple[tuple[str, ...], ...] = ()
    cluster_details: tuple[dict[str, Any], ...] = field(default_factory=tuple)


def normalize_domain(domain: str) -> str:
    d = (domain or "").strip().lower()
    return d[4:] if d.startswith("www.") else d


def _domain_matches(domain: str, suffixes: tuple[str, ...]) -> bool:
    return any(domain == s or domain.endswith("." + s) for s in suffixes)


def classify_source_tier(domain: str, source_type: str = "") -> str:
    """结合显式 source_type 与域名规则确定信源权威层级。"""
    st = (source_type or "").strip().lower()
    d = normalize_domain(domain)

    if st in ("official_standard", "standard") or _domain_matches(d, _STANDARD_DOMAINS):
        return "official_standard"
    if (
        st == "academic"
        or d in ("arxiv", "pubmed", "semantic_scholar")
        or _domain_matches(d, _ACADEMIC_DOMAINS)
        or d.endswith(_ACADEMIC_TLDS)
    ):
        return "academic"
    if st == "vendor_datasheet":
        return "vendor_datasheet"
    if st in ("low_trust", "reprint") or _domain_matches(d, _LOW_TRUST_DOMAINS):
        return "low_trust"
    return "web"


def source_weight(domain: str, source_type: str = "") -> float:
    return SOURCE_WEIGHTS.get(classify_source_tier(domain, source_type), 1.0)


def normalize_snippet_for_fingerprint(text: str) -> str:
    """清洗引文摘录用于指纹比对：去除 URL、转载署名头、标点与空白。"""
    s = (text or "").strip().lower()
    if not s:
        return ""
    s = _URL_RE.sub("", s)
    s = _NOISE_PREFIX_RE.sub("", s)
    return _PUNCT_SPACE_RE.sub("", s)


def char_ngrams(normalized_text: str, n: int = 3) -> set[str]:
    """生成字符 n-gram 集合（中英文混合工科文本下抗分词边界抖动）。"""
    if not normalized_text:
        return set()
    if len(normalized_text) < n:
        return {normalized_text}
    return {normalized_text[i:i + n] for i in range(len(normalized_text) - n + 1)}


def snippet_similarity(text_a: str, text_b: str, ngram_size: int = 3) -> float:
    """计算两段摘录的字符 n-gram Jaccard 相似度（0.0 ~ 1.0）。"""
    na = normalize_snippet_for_fingerprint(text_a)
    nb = normalize_snippet_for_fingerprint(text_b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ga = char_ngrams(na, ngram_size)
    gb = char_ngrams(nb, ngram_size)
    union = ga | gb
    return len(ga & gb) / len(union) if union else 0.0


def _as_citation_dict(item: Any) -> dict[str, str]:
    if hasattr(item, "model_dump"):
        d = item.model_dump()
    elif isinstance(item, dict):
        d = item
    else:
        d = {
            "domain": getattr(item, "domain", ""),
            "snippet": getattr(item, "snippet", ""),
            "source_type": getattr(item, "source_type", ""),
        }
    return {
        "domain": normalize_domain(str(d.get("domain", "") or "")),
        "snippet": str(d.get("snippet", "") or ""),
        "source_type": str(d.get("source_type", "") or ""),
    }


def _dedup_by_domain(citations: Iterable[Any], min_chars: int) -> list[dict[str, Any]]:
    """按根域名去重，同域名保留最高权威层级与最长摘录。"""
    by_domain: dict[str, dict[str, Any]] = {}
    for raw in citations or []:
        c = _as_citation_dict(raw)
        dom = c["domain"]
        if not dom:
            continue
        tier = classify_source_tier(dom, c["source_type"])
        wt = SOURCE_WEIGHTS.get(tier, 1.0)
        norm_txt = normalize_snippet_for_fingerprint(c["snippet"])
        prev = by_domain.get(dom)
        if prev is None:
            by_domain[dom] = {
                "domain": dom,
                "tier": tier,
                "weight": wt,
                "norm_text": norm_txt,
            }
            continue
        if wt > prev["weight"]:
            prev["weight"] = wt
            prev["tier"] = tier
        if len(norm_txt) > len(prev["norm_text"]):
            prev["norm_text"] = norm_txt

    entries = list(by_domain.values())
    for entry in entries:
        txt = entry["norm_text"]
        entry["ngrams"] = char_ngrams(txt) if len(txt) >= min_chars else set()
    return entries


def _cluster_by_fingerprint(
    entries: list[dict[str, Any]], threshold: float
) -> list[list[dict[str, Any]]]:
    """基于字符 n-gram Jaccard 与并查集将高度相似的跨域名引文归为同一内容簇。"""
    n = len(entries)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        gi = entries[i]["ngrams"]
        if not gi:
            continue
        for j in range(i + 1, n):
            gj = entries[j]["ngrams"]
            if not gj:
                continue
            inter = len(gi & gj)
            if inter and (inter / len(gi | gj)) >= threshold:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri

    groups: dict[int, list[dict[str, Any]]] = {}
    for idx, entry in enumerate(entries):
        groups.setdefault(find(idx), []).append(entry)
    return list(groups.values())


def evaluate_independent_sources(
    citations: Iterable[Any],
    sim_threshold: float | None = None,
    min_fingerprint_chars: int | None = None,
) -> SourceIndependenceResult:
    """执行「根域名去重 → 内容指纹聚类 → 簇内最高权威加权」三步评估。"""
    threshold = (
        config.DUAL_KB_SOURCE_SIM_THRESHOLD
        if sim_threshold is None
        else float(sim_threshold)
    )
    min_chars = (
        config.DUAL_KB_FINGERPRINT_MIN_CHARS
        if min_fingerprint_chars is None
        else int(min_fingerprint_chars)
    )

    entries = _dedup_by_domain(citations, min_chars)
    if not entries:
        return SourceIndependenceResult(raw_domain_count=0, cluster_count=0, weighted_score=0.0)

    clusters = _cluster_by_fingerprint(entries, threshold)
    duplicate_clusters: list[tuple[str, ...]] = []
    cluster_details: list[dict[str, Any]] = []
    total_weight = 0.0

    for members in clusters:
        doms = tuple(sorted(m["domain"] for m in members))
        best = max(members, key=lambda m: m["weight"])
        total_weight += best["weight"]
        if len(doms) > 1:
            duplicate_clusters.append(doms)
        cluster_details.append({
            "domains": list(doms),
            "tier": best["tier"],
            "weight": best["weight"],
            "reprint_merged": len(doms) > 1,
        })

    return SourceIndependenceResult(
        raw_domain_count=len(entries),
        cluster_count=len(clusters),
        weighted_score=round(total_weight, 4),
        duplicate_clusters=tuple(duplicate_clusters),
        cluster_details=tuple(cluster_details),
    )
