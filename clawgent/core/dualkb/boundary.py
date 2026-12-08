"""工科工况边界条件的结构化解析、单位归一化与读前硬过滤（Conditional Gate）。

核心机制（纯确定性、零 LLM 开销）：
1. 入库/解析侧：把常见工科工况参数（温度、压力、pH、浓度、流速、标准号）解析为
   归一化后的标准物理量区间 (metric_key, min_val, max_val, unit, standard_code)。
2. 读路径侧：从用户查询中抽取显式工况约束，与候选卡片的结构化边界做确定性区间
   相交 / 同族标准版本比对；发现无交集或同族标准版本冲突即判定越界。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Optional

_EPS = 1e-9
_NUM = r"[+-]?\d+(?:\.\d+)?"
_GE_PREFIX = r"(?:>=|≥|不低于|不少于|大于等于|高于|大于|>)"
_LE_PREFIX = r"(?:<=|≤|不超过|不高于|小于等于|低于|小于|<)"
_RANGE_JOIN = rf"\s*(?:[~～—–]|至|到|-(?=\s*{_NUM}))\s*"

# 常见标准号：GB/T 150.3-2024, GB 150-2011, HG/T 20580-2020, ASTM A240-22, ISO 9001:2015 等
_STD_PATTERN = re.compile(
    r"(?P<prefix>GB/T|GB|HG/T|HG|JB/T|JB|SH/T|SH|NB/T|NB|SY/T|SY|DL/T|DL|YB/T|YB|"
    r"ISO|IEC|ASTM|ASME|API|DIN|EN|JIS)"
    r"[\s\-]*"
    r"(?P<code>[A-Z]?\d+(?:\.\d+)*(?:-[A-Z0-9]+)?)"
    r"(?:[\-:](?P<year>(?:19|20)\d{2}))?",
    re.IGNORECASE,
)
_STD_TAIL_YEAR_RE = re.compile(r"^(?P<base>.+)-(?P<yr>(?:19|20)\d{2})$")

# 无单位兜底公共正则（仅在参数名明确指明物理量时使用）
_BARE_RANGE_RE = re.compile(rf"(?P<v1>{_NUM}){_RANGE_JOIN}(?P<v2>{_NUM})")
_BARE_GE_RE = re.compile(rf"{_GE_PREFIX}\s*(?P<v>{_NUM})")
_BARE_LE_RE = re.compile(rf"{_LE_PREFIX}\s*(?P<v>{_NUM})")
_BARE_POINT_RE = re.compile(rf"(?P<v>{_NUM})")

# pH 专用预编译正则
_PH_RANGE_RE = re.compile(
    rf"pH(?:值)?\s*(?:=|为|:|：)?\s*(?P<v1>{_NUM})\s*(?:[~～—–]|至|到|-)\s*(?P<v2>{_NUM})",
    re.IGNORECASE,
)
_PH_GE_RE = re.compile(rf"pH(?:值)?\s*{_GE_PREFIX}\s*(?P<v>{_NUM})", re.IGNORECASE)
_PH_LE_RE = re.compile(rf"pH(?:值)?\s*{_LE_PREFIX}\s*(?P<v>{_NUM})", re.IGNORECASE)
_PH_POINT_RE = re.compile(rf"pH(?:值)?\s*(?:=|为|:|：)?\s*(?P<v>{_NUM})", re.IGNORECASE)

_PRESSURE_FACTORS: dict[str, float] = {
    "gpa": 1000.0,
    "mpa": 1.0,
    "兆帕": 1.0,
    "kpa": 1e-3,
    "千帕": 1e-3,
    "pa": 1e-6,
    "帕斯卡": 1e-6,
    "bar": 0.1,
    "atm": 0.101325,
    "psi": 0.00689476,
}
_CONCENTRATION_FACTORS: dict[str, float] = {
    "ppb": 1e-3,
    "ppm": 1.0,
    "mg/l": 1.0,
    "mg·l-1": 1.0,
    "g/l": 1000.0,
}
_VELOCITY_FACTORS: dict[str, float] = {
    "m/s": 1.0,
    "cm/s": 1e-2,
    "mm/s": 1e-3,
}

# 参数名关键词 → 物理量映射
_PARAM_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("temperature_c", ("温", "temp")),
    ("pressure_mpa", ("压", "press")),
    ("ph", ("ph", "酸碱")),
    ("concentration_ppm", ("浓度", "含量", "氯离子", "conc", "cl-")),
    ("velocity_ms", ("流速", "速度", "velocity", "flow")),
    ("standard_code", ("标准", "规范", "standard", "规程")),
)


@dataclass(frozen=True)
class NormalizedBoundary:
    """归一化后的单条结构化工况约束。"""

    metric_key: str
    min_val: Optional[float] = None
    max_val: Optional[float] = None
    unit: str = ""
    standard_code: str = ""
    standard_family: str = ""
    standard_year: str = ""
    raw_parameter: str = ""
    raw_value: str = ""

    def format_range(self) -> str:
        """面向错误提示与越界标注的可读范围文本。"""
        if self.standard_code:
            return self.standard_code
        u = self.unit
        if self.min_val is not None and self.max_val is not None:
            if math.isclose(self.min_val, self.max_val, abs_tol=_EPS):
                return f"{_fmt_num(self.min_val)}{u}"
            return f"[{_fmt_num(self.min_val)}{u}, {_fmt_num(self.max_val)}{u}]"
        if self.min_val is not None:
            return f">= {_fmt_num(self.min_val)}{u}"
        if self.max_val is not None:
            return f"<= {_fmt_num(self.max_val)}{u}"
        return self.raw_value or "未指定"


@dataclass(frozen=True)
class BoundaryCheckResult:
    """查询工况与卡片工况的确定性兼容性判定结果。"""

    compatible: bool
    reason: str = ""
    matched_metrics: tuple[str, ...] = ()
    mismatched_metric: str = ""


def _fmt_num(val: float) -> str:
    if math.isclose(val, round(val), abs_tol=1e-6):
        return str(int(round(val)))
    return f"{val:.4g}"


def _convert_temperature(val: float, unit: str) -> float:
    u = unit.strip().lower().replace(" ", "")
    if "f" in u or "℉" in u or "华氏" in u:
        return (val - 32.0) * 5.0 / 9.0
    if u == "k" or "开尔文" in u:
        return val - 273.15
    return val


def _scale_converter(factors: dict[str, float]) -> Callable[[float, str], float]:
    def _convert(val: float, unit: str) -> float:
        return val * factors.get(unit.strip().lower(), 1.0)
    return _convert


class _NumericMetricSpec:
    """单个数值物理量的预编译正则与单位换算规格，避免每次解析重复编译。"""

    def __init__(
        self,
        metric_key: str,
        unit_pattern: str,
        converter: Callable[[float, str], float],
        canonical_unit: str,
    ) -> None:
        self.metric_key = metric_key
        self.converter = converter
        self.canonical_unit = canonical_unit
        self.pat_range = re.compile(
            rf"(?P<v1>{_NUM})\s*(?P<u1>{unit_pattern})?{_RANGE_JOIN}"
            rf"(?P<v2>{_NUM})\s*(?P<u2>{unit_pattern})",
            re.IGNORECASE,
        )
        self.pat_ge = re.compile(rf"{_GE_PREFIX}\s*(?P<v>{_NUM})\s*(?P<u>{unit_pattern})", re.IGNORECASE)
        self.pat_le = re.compile(rf"{_LE_PREFIX}\s*(?P<v>{_NUM})\s*(?P<u>{unit_pattern})", re.IGNORECASE)
        self.pat_suffix_ge = re.compile(
            rf"(?P<v>{_NUM})\s*(?P<u>{unit_pattern})\s*(?:及以上|以上)", re.IGNORECASE,
        )
        self.pat_suffix_le = re.compile(
            rf"(?P<v>{_NUM})\s*(?P<u>{unit_pattern})\s*(?:及以下|以下)", re.IGNORECASE,
        )
        self.pat_point = re.compile(rf"(?P<v>{_NUM})\s*(?P<u>{unit_pattern})", re.IGNORECASE)

    def parse(self, text: str, allow_unitless: bool = False) -> Optional[NormalizedBoundary]:
        s = (text or "").strip()
        if not s:
            return None

        m = self.pat_range.search(s)
        if m:
            u2 = m.group("u2")
            a = self.converter(float(m.group("v1")), m.group("u1") or u2)
            b = self.converter(float(m.group("v2")), u2)
            lo, hi = (a, b) if a <= b else (b, a)
            return NormalizedBoundary(
                metric_key=self.metric_key, min_val=lo, max_val=hi,
                unit=self.canonical_unit, raw_value=m.group(0),
            )

        for pat, is_lower in (
            (self.pat_ge, True),
            (self.pat_le, False),
            (self.pat_suffix_ge, True),
            (self.pat_suffix_le, False),
        ):
            m = pat.search(s)
            if m:
                v = self.converter(float(m.group("v")), m.group("u"))
                return NormalizedBoundary(
                    metric_key=self.metric_key,
                    min_val=v if is_lower else None,
                    max_val=None if is_lower else v,
                    unit=self.canonical_unit,
                    raw_value=m.group(0),
                )

        m = self.pat_point.search(s)
        if m:
            v = self.converter(float(m.group("v")), m.group("u"))
            return NormalizedBoundary(
                metric_key=self.metric_key, min_val=v, max_val=v,
                unit=self.canonical_unit, raw_value=m.group(0),
            )

        if allow_unitless:
            return _parse_bare_interval(s, self.metric_key, self.canonical_unit)
        return None


def _parse_bare_interval(text: str, metric_key: str, canonical_unit: str) -> Optional[NormalizedBoundary]:
    """无单位兜底解析：仅在参数名明确指明物理量时调用。"""
    m = _BARE_RANGE_RE.search(text)
    if m:
        a, b = float(m.group("v1")), float(m.group("v2"))
        lo, hi = (a, b) if a <= b else (b, a)
        return NormalizedBoundary(
            metric_key=metric_key, min_val=lo, max_val=hi,
            unit=canonical_unit, raw_value=m.group(0),
        )
    m = _BARE_GE_RE.search(text)
    if m:
        return NormalizedBoundary(
            metric_key=metric_key, min_val=float(m.group("v")),
            unit=canonical_unit, raw_value=m.group(0),
        )
    m = _BARE_LE_RE.search(text)
    if m:
        return NormalizedBoundary(
            metric_key=metric_key, max_val=float(m.group("v")),
            unit=canonical_unit, raw_value=m.group(0),
        )
    m = _BARE_POINT_RE.search(text)
    if m:
        v = float(m.group("v"))
        return NormalizedBoundary(
            metric_key=metric_key, min_val=v, max_val=v,
            unit=canonical_unit, raw_value=m.group(0),
        )
    return None


def _parse_ph(text: str, allow_unitless: bool = False) -> Optional[NormalizedBoundary]:
    s = (text or "").strip()
    if not s:
        return None
    m = _PH_RANGE_RE.search(s)
    if m:
        a, b = float(m.group("v1")), float(m.group("v2"))
        lo, hi = (a, b) if a <= b else (b, a)
        return NormalizedBoundary(metric_key="ph", min_val=lo, max_val=hi, unit="pH", raw_value=m.group(0))
    m = _PH_GE_RE.search(s)
    if m:
        return NormalizedBoundary(metric_key="ph", min_val=float(m.group("v")), unit="pH", raw_value=m.group(0))
    m = _PH_LE_RE.search(s)
    if m:
        return NormalizedBoundary(metric_key="ph", max_val=float(m.group("v")), unit="pH", raw_value=m.group(0))
    m = _PH_POINT_RE.search(s)
    if m:
        v = float(m.group("v"))
        return NormalizedBoundary(metric_key="ph", min_val=v, max_val=v, unit="pH", raw_value=m.group(0))
    if allow_unitless:
        return _parse_bare_interval(s, "ph", "pH")
    return None


# 预编译的物理量解析表（不盲目捕获任意 %，防止把腐蚀率百分比误判为浓度）
_NUMERIC_SPECS: tuple[_NumericMetricSpec, ...] = (
    _NumericMetricSpec(
        "temperature_c",
        r"(?:°\s*[CF]|℃|℉|摄氏度|华氏度|开尔文|(?<=\d)\s*K\b)",
        _convert_temperature,
        "°C",
    ),
    _NumericMetricSpec(
        "pressure_mpa",
        r"(?:GPa|MPa|kPa|Pa|bar|atm|psi|兆帕|千帕|帕斯卡)",
        _scale_converter(_PRESSURE_FACTORS),
        "MPa",
    ),
    _NumericMetricSpec(
        "concentration_ppm",
        r"(?:ppm|ppb|mg/L|mg·L-1|g/L|mol/L)",
        _scale_converter(_CONCENTRATION_FACTORS),
        "ppm",
    ),
    _NumericMetricSpec(
        "velocity_ms",
        r"(?:m/s|cm/s|mm/s)",
        _scale_converter(_VELOCITY_FACTORS),
        "m/s",
    ),
)

_METRIC_PARSERS: tuple[tuple[str, Callable[[str, bool], Optional[NormalizedBoundary]]], ...] = (
    *((spec.metric_key, spec.parse) for spec in _NUMERIC_SPECS),
    ("ph", _parse_ph),
)
_METRIC_PARSER_MAP = dict(_METRIC_PARSERS)


def _normalize_standard(match: re.Match) -> NormalizedBoundary:
    prefix = match.group("prefix").upper()
    code = match.group("code").upper()
    year = (match.group("year") or "").strip()
    if not year:
        m_tail = _STD_TAIL_YEAR_RE.match(code)
        if m_tail:
            code = m_tail.group("base")
            year = m_tail.group("yr")
    family = f"{prefix} {code}".strip()
    full = f"{family}-{year}" if year else family
    return NormalizedBoundary(
        metric_key="standard_code",
        standard_code=full,
        standard_family=family,
        standard_year=year,
        raw_value=match.group(0),
    )


def _infer_metric_from_param(parameter: str) -> Optional[str]:
    p = (parameter or "").strip().lower()
    if not p:
        return None
    for metric_key, keywords in _PARAM_KEYWORDS:
        if any(k in p for k in keywords):
            return metric_key
    return None


def parse_boundary_condition(parameter: str, value_range: str) -> Optional[NormalizedBoundary]:
    """解析单条 (parameter, value_range) 为结构化物理量边界；无法数值化则返回 None。"""
    param = (parameter or "").strip()
    val = (value_range or "").strip()
    if not val:
        return None

    inferred = _infer_metric_from_param(param)

    # 优先检测标准号
    m_std = _STD_PATTERN.search(val)
    if m_std and (inferred in (None, "standard_code")):
        return replace(_normalize_standard(m_std), raw_parameter=param, raw_value=val)

    # 参数名明确给出物理量时优先按该物理量解析（允许无单位兜底）
    if inferred and inferred in _METRIC_PARSER_MAP:
        res = _METRIC_PARSER_MAP[inferred](val, True)
        if res is not None:
            return replace(res, raw_parameter=param, raw_value=val)

    # 未指明参数名时仅按显式单位解析，避免误捕无关数字
    for _key, parser in _METRIC_PARSERS:
        res = parser(val, False)
        if res is not None:
            return replace(res, raw_parameter=param, raw_value=val)
    return None


def extract_query_conditions(query: str) -> list[NormalizedBoundary]:
    """从自然语言查询中确定性抽取显式工况约束（只抽带明确单位或标准号的约束）。"""
    q = (query or "").strip()
    if not q:
        return []

    found: list[NormalizedBoundary] = []
    for _key, parser in _METRIC_PARSERS:
        res = parser(q, False)
        if res is not None:
            found.append(res)

    seen_std: set[str] = set()
    for m in _STD_PATTERN.finditer(q):
        nb = _normalize_standard(m)
        if nb.standard_code not in seen_std:
            seen_std.add(nb.standard_code)
            found.append(nb)
    return found


def parse_boundaries_from_card_text(card_text: str) -> list[NormalizedBoundary]:
    """兼容历史旧卡片：当 metadata/SQL 无结构化字段时，从「适用工况: ...」行兜底解析。"""
    if not card_text:
        return []
    m = re.search(r"适用工况[:：]\s*(.+)", card_text)
    if not m:
        return []
    line = m.group(1).strip()
    if not line or line == "未标注":
        return []

    out: list[NormalizedBoundary] = []
    for seg in re.split(r"[;；]", line):
        seg = seg.strip()
        if not seg:
            continue
        if "=" in seg:
            param, val = seg.split("=", 1)
            nb = parse_boundary_condition(param.strip(), val.strip())
            if nb is not None:
                out.append(nb)
        else:
            out.extend(extract_query_conditions(seg))
    return out


def boundaries_from_dicts(items: Iterable[dict | Any]) -> list[NormalizedBoundary]:
    """将 BoundaryCondition 列表或 dict 列表统一转为 NormalizedBoundary 列表。"""
    out: list[NormalizedBoundary] = []
    for item in items or []:
        if isinstance(item, NormalizedBoundary):
            out.append(item)
            continue
        if hasattr(item, "model_dump"):
            d = item.model_dump()
        elif isinstance(item, dict):
            d = item
        else:
            continue

        metric_key = str(d.get("metric_key") or "").strip()
        param = str(d.get("parameter") or "").strip()
        val = str(d.get("value_range") or "").strip()

        if metric_key == "standard_code" and d.get("standard_code"):
            m = _STD_PATTERN.search(str(d["standard_code"]))
            if m:
                out.append(replace(_normalize_standard(m), raw_parameter=param, raw_value=val))
                continue

        if metric_key and (d.get("min_val") is not None or d.get("max_val") is not None):
            out.append(NormalizedBoundary(
                metric_key=metric_key,
                min_val=float(d["min_val"]) if d.get("min_val") is not None else None,
                max_val=float(d["max_val"]) if d.get("max_val") is not None else None,
                unit=str(d.get("unit") or ""),
                raw_parameter=param,
                raw_value=val,
            ))
            continue

        parsed = parse_boundary_condition(param, val)
        if parsed is not None:
            out.append(parsed)
    return out


def boundaries_from_metadata_json(raw_json: Any) -> list[NormalizedBoundary]:
    if not raw_json:
        return []
    if isinstance(raw_json, str):
        try:
            data = json.loads(raw_json)
        except (TypeError, ValueError):
            return []
    elif isinstance(raw_json, list):
        data = raw_json
    else:
        return []
    return boundaries_from_dicts(data)


def _intervals_overlap(
    q_min: Optional[float], q_max: Optional[float],
    c_min: Optional[float], c_max: Optional[float],
) -> bool:
    """判定闭区间 [q_min, q_max] 与 [c_min, c_max] 是否存在交集（None 表示无界）。"""
    lo = max(q_min if q_min is not None else -math.inf, c_min if c_min is not None else -math.inf)
    hi = min(q_max if q_max is not None else math.inf, c_max if c_max is not None else math.inf)
    return lo <= hi + _EPS


def check_boundary_compatibility(
    query_conditions: Iterable[NormalizedBoundary],
    card_conditions: Iterable[NormalizedBoundary],
) -> BoundaryCheckResult:
    """确定性工况兼容性校验（Conditional Gate）。

    - 查询无显式工况，或卡片未约束该物理量 → 放行。
    - 同数值物理量：卡片多条条件满足任一相交即放行，全部无交集则判越界。
    - 标准号：同标准族且显式年份不同（如 GB/T 150-2024 vs GB/T 150-2011）判越界。
    """
    q_list = list(query_conditions or [])
    c_list = list(card_conditions or [])
    if not q_list or not c_list:
        return BoundaryCheckResult(compatible=True)

    cards_by_metric: dict[str, list[NormalizedBoundary]] = {}
    for cc in c_list:
        cards_by_metric.setdefault(cc.metric_key, []).append(cc)

    matched: list[str] = []
    for qc in q_list:
        same_metric_cards = cards_by_metric.get(qc.metric_key)
        if not same_metric_cards:
            continue

        if qc.metric_key == "standard_code":
            if qc.standard_family and qc.standard_year:
                same_family = [
                    cc for cc in same_metric_cards
                    if cc.standard_family == qc.standard_family and cc.standard_year
                ]
                if same_family and all(cc.standard_year != qc.standard_year for cc in same_family):
                    card_stds = ", ".join(cc.standard_code for cc in same_family)
                    return BoundaryCheckResult(
                        compatible=False,
                        reason=f"标准版本不匹配: 查询={qc.standard_code}, 卡片适用={card_stds}",
                        matched_metrics=tuple(matched),
                        mismatched_metric="standard_code",
                    )
                if same_family:
                    matched.append("standard_code")
            continue

        overlapped = any(
            _intervals_overlap(qc.min_val, qc.max_val, cc.min_val, cc.max_val)
            for cc in same_metric_cards
        )
        if not overlapped:
            card_desc = " / ".join(cc.format_range() for cc in same_metric_cards)
            label = same_metric_cards[0].raw_parameter or qc.metric_key
            return BoundaryCheckResult(
                compatible=False,
                reason=f"{label}越界: 查询={qc.format_range()}, 卡片适用={card_desc}",
                matched_metrics=tuple(matched),
                mismatched_metric=qc.metric_key,
            )
        matched.append(qc.metric_key)

    return BoundaryCheckResult(compatible=True, matched_metrics=tuple(matched))
