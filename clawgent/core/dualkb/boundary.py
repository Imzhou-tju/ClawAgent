"""工科工况边界条件的结构化解析、单位归一化与读前硬过滤（Conditional Gate）。

解决 Badcase：
向量检索对数值区间极不敏感（如查询「316L 在 150°C 氯离子下的点蚀」时，
极易高分召回「适用工况: 20°C ~ 80°C」的卡片）。若仅把工况拼进自然语言文本，
无法阻断越界参数混入结论。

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
from dataclasses import dataclass
from typing import Any, Iterable, Optional

_EPS = 1e-9

# ---------------------------------------------------------------------------
# 物理量与单位换算表（统一归一化到标准工程单位）
# ---------------------------------------------------------------------------

# 数值模式：支持可选正负号与小数
_NUM = r"[+-]?\d+(?:\.\d+)?"
# 区间连接符：~ / ～ / - / — / – / 至 / 到
_RANGE_SEP = r"(?:\s*(?:[~～—–]|至|到|(?<!\S)-(?!\S)|(?<=\d)\s*-\s*(?=[+-]?\d))\s*)"

# 常见标准号：GB/T 150.3-2024, GB 150-2011, HG/T 20580-2020, ASTM A240-22,
# ASME BPVC VIII-1, ISO 9001:2015, API 650 等
_STD_PATTERN = re.compile(
    r"(?P<prefix>GB/T|GB|HG/T|HG|JB/T|JB|SH/T|SH|NB/T|NB|SY/T|SY|DL/T|DL|YB/T|YB|"
    r"ISO|IEC|ASTM|ASME|API|DIN|EN|JIS)"
    r"[\s\-]*"
    r"(?P<code>[A-Z]?\d+(?:\.\d+)*(?:-[A-Z0-9]+)?)"
    r"(?:[\-:](?P<year>(?:19|20)\d{2}))?",
    re.IGNORECASE,
)

# 温度单位正则（带明确度数符号或摄氏/华氏/开尔文描述，避免把普通字母 C/K 误判）
_TEMP_UNIT = r"(?:°\s*[CF]|℃|℉|摄氏度|华氏度|开尔文|(?<=\d)\s*K\b)"
# 压力单位正则
_PRESS_UNIT = r"(?:GPa|MPa|kPa|Pa|bar|atm|psi|兆帕|千帕|帕斯卡)"
# 浓度单位正则（ppm / mg/L / g/L，不盲目捕获任意 % 以防误判非浓度比例）
_CONC_UNIT = r"(?:ppm|ppb|mg/L|mg·L-1|g/L|mol/L)"
# 流速单位正则
_VEL_UNIT = r"(?:m/s|cm/s|mm/s)"

# 比较符词表（前缀型；"以上/以下"由后缀正则单独处理）
_GE_PREFIX = r"(?:>=|≥|不低于|不少于|大于等于|高于|大于|>)"
_LE_PREFIX = r"(?:<=|≤|不超过|不高于|小于等于|低于|小于|<)"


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


def _convert_pressure(val: float, unit: str) -> float:
    u = unit.strip().lower()
    if u == "gpa":
        return val * 1000.0
    if u in ("mpa", "兆帕"):
        return val
    if u in ("kpa", "千帕"):
        return val / 1000.0
    if u in ("pa", "帕斯卡"):
        return val / 1_000_000.0
    if u == "bar":
        return val * 0.1
    if u == "atm":
        return val * 0.101325
    if u == "psi":
        return val * 0.00689476
    return val


def _convert_concentration(val: float, unit: str) -> float:
    u = unit.strip().lower()
    if u == "ppb":
        return val / 1000.0
    if u == "g/l":
        return val * 1000.0
    # ppm 与 mg/L 在稀水溶液中近似 1:1
    return val


def _convert_velocity(val: float, unit: str) -> float:
    u = unit.strip().lower()
    if u == "cm/s":
        return val / 100.0
    if u == "mm/s":
        return val / 1000.0
    return val


def _normalize_standard(match: re.Match) -> NormalizedBoundary:
    prefix = match.group("prefix").upper()
    code = match.group("code").upper()
    year = (match.group("year") or "").strip()
    # 如果 code 尾部误吞了 4 位年份（如 GB/T 150-2024），拆分出来
    if not year:
        m_tail = re.match(r"^(?P<base>.+)-(?P<yr>(?:19|20)\d{2})$", code)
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
    if any(k in p for k in ("温", "temp")):
        return "temperature_c"
    if any(k in p for k in ("压", "press")):
        return "pressure_mpa"
    if "ph" in p or "酸碱" in p:
        return "ph"
    if any(k in p for k in ("浓度", "含量", "氯离子", "conc", "cl-")):
        return "concentration_ppm"
    if any(k in p for k in ("流速", "速度", "velocity", "flow")):
        return "velocity_ms"
    if any(k in p for k in ("标准", "规范", "standard", "规程")):
        return "standard_code"
    return None


def _parse_numeric_interval(
    text: str,
    metric_key: str,
    unit_pattern: str,
    converter,
    canonical_unit: str,
    allow_unitless: bool = False,
) -> Optional[NormalizedBoundary]:
    """从文本中解析指定物理量的区间、单边不等式或点值。"""
    s = (text or "").strip()
    if not s:
        return None

    # 1. 显式双端区间：如 "20°C ~ 80°C" / "20 ~ 80°C" / "-10~50℃"
    pat_range = re.compile(
        rf"(?P<v1>{_NUM})\s*(?P<u1>{unit_pattern})?"
        rf"\s*(?:[~～—–]|至|到|-(?=\s*{_NUM}))\s*"
        rf"(?P<v2>{_NUM})\s*(?P<u2>{unit_pattern})",
        re.IGNORECASE,
    )
    m = pat_range.search(s)
    if m:
        u2 = m.group("u2")
        u1 = m.group("u1") or u2
        a = converter(float(m.group("v1")), u1)
        b = converter(float(m.group("v2")), u2)
        lo, hi = (a, b) if a <= b else (b, a)
        return NormalizedBoundary(
            metric_key=metric_key, min_val=lo, max_val=hi,
            unit=canonical_unit, raw_value=m.group(0),
        )

    # 2. 单边前缀不等式：如 ">= 150°C"、"低于 80°C"、"不超过 2.5 MPa"
    pat_ge = re.compile(
        rf"{_GE_PREFIX}\s*(?P<v>{_NUM})\s*(?P<u>{unit_pattern})",
        re.IGNORECASE,
    )
    m = pat_ge.search(s)
    if m:
        v = converter(float(m.group("v")), m.group("u"))
        return NormalizedBoundary(
            metric_key=metric_key, min_val=v, max_val=None,
            unit=canonical_unit, raw_value=m.group(0),
        )

    pat_le = re.compile(
        rf"{_LE_PREFIX}\s*(?P<v>{_NUM})\s*(?P<u>{unit_pattern})",
        re.IGNORECASE,
    )
    m = pat_le.search(s)
    if m:
        v = converter(float(m.group("v")), m.group("u"))
        return NormalizedBoundary(
            metric_key=metric_key, min_val=None, max_val=v,
            unit=canonical_unit, raw_value=m.group(0),
        )

    # 3. 后缀型单边不等式：如 "150°C以上" / "80℃以下"
    pat_suffix_ge = re.compile(
        rf"(?P<v>{_NUM})\s*(?P<u>{unit_pattern})\s*(?:及以上|以上)",
        re.IGNORECASE,
    )
    m = pat_suffix_ge.search(s)
    if m:
        v = converter(float(m.group("v")), m.group("u"))
        return NormalizedBoundary(
            metric_key=metric_key, min_val=v, max_val=None,
            unit=canonical_unit, raw_value=m.group(0),
        )

    pat_suffix_le = re.compile(
        rf"(?P<v>{_NUM})\s*(?P<u>{unit_pattern})\s*(?:及以下|以下)",
        re.IGNORECASE,
    )
    m = pat_suffix_le.search(s)
    if m:
        v = converter(float(m.group("v")), m.group("u"))
        return NormalizedBoundary(
            metric_key=metric_key, min_val=None, max_val=v,
            unit=canonical_unit, raw_value=m.group(0),
        )

    # 4. 带单位单点值：如 "150°C"、"2.5 MPa"
    pat_point = re.compile(
        rf"(?P<v>{_NUM})\s*(?P<u>{unit_pattern})",
        re.IGNORECASE,
    )
    m = pat_point.search(s)
    if m:
        v = converter(float(m.group("v")), m.group("u"))
        return NormalizedBoundary(
            metric_key=metric_key, min_val=v, max_val=v,
            unit=canonical_unit, raw_value=m.group(0),
        )

    # 5. 无单位兜底（仅当 parameter 明确指明了物理量时启用，例如 parameter="工作温度", value_range="20~80"）
    if allow_unitless:
        pat_bare_range = re.compile(
            rf"(?P<v1>{_NUM})\s*(?:[~～—–]|至|到|-(?=\s*{_NUM}))\s*(?P<v2>{_NUM})"
        )
        m = pat_bare_range.search(s)
        if m:
            a, b = float(m.group("v1")), float(m.group("v2"))
            lo, hi = (a, b) if a <= b else (b, a)
            return NormalizedBoundary(
                metric_key=metric_key, min_val=lo, max_val=hi,
                unit=canonical_unit, raw_value=m.group(0),
            )
        m_ge = re.search(rf"{_GE_PREFIX}\s*(?P<v>{_NUM})", s)
        if m_ge:
            return NormalizedBoundary(
                metric_key=metric_key, min_val=float(m_ge.group("v")), max_val=None,
                unit=canonical_unit, raw_value=m_ge.group(0),
            )
        m_le = re.search(rf"{_LE_PREFIX}\s*(?P<v>{_NUM})", s)
        if m_le:
            return NormalizedBoundary(
                metric_key=metric_key, min_val=None, max_val=float(m_le.group("v")),
                unit=canonical_unit, raw_value=m_le.group(0),
            )
        m_pt = re.search(rf"(?P<v>{_NUM})", s)
        if m_pt:
            v = float(m_pt.group("v"))
            return NormalizedBoundary(
                metric_key=metric_key, min_val=v, max_val=v,
                unit=canonical_unit, raw_value=m_pt.group(0),
            )

    return None


def _parse_ph(text: str, allow_bare: bool = False) -> Optional[NormalizedBoundary]:
    s = (text or "").strip()
    if not s:
        return None
    # pH 范围：如 "pH 3~5"、"pH=2.5-4.5"、"pH值 6 至 8"
    m = re.search(
        rf"pH(?:值)?\s*(?:=|为|:|：)?\s*(?P<v1>{_NUM})\s*(?:[~～—–]|至|到|-)\s*(?P<v2>{_NUM})",
        s, re.IGNORECASE,
    )
    if m:
        a, b = float(m.group("v1")), float(m.group("v2"))
        lo, hi = (a, b) if a <= b else (b, a)
        return NormalizedBoundary(metric_key="ph", min_val=lo, max_val=hi, unit="pH", raw_value=m.group(0))
    m = re.search(rf"pH(?:值)?\s*{_GE_PREFIX}\s*(?P<v>{_NUM})", s, re.IGNORECASE)
    if m:
        return NormalizedBoundary(metric_key="ph", min_val=float(m.group("v")), unit="pH", raw_value=m.group(0))
    m = re.search(rf"pH(?:值)?\s*{_LE_PREFIX}\s*(?P<v>{_NUM})", s, re.IGNORECASE)
    if m:
        return NormalizedBoundary(metric_key="ph", max_val=float(m.group("v")), unit="pH", raw_value=m.group(0))
    m = re.search(rf"pH(?:值)?\s*(?:=|为|:|：)?\s*(?P<v>{_NUM})", s, re.IGNORECASE)
    if m:
        v = float(m.group("v"))
        return NormalizedBoundary(metric_key="ph", min_val=v, max_val=v, unit="pH", raw_value=m.group(0))
    if allow_bare:
        return _parse_numeric_interval(s, "ph", r"pH", lambda v, _: v, "pH", allow_unitless=True)
    return None


def parse_boundary_condition(parameter: str, value_range: str) -> Optional[NormalizedBoundary]:
    """解析单条 (parameter, value_range) 为结构化物理量边界；无法数值化则返回 None。"""
    param = (parameter or "").strip()
    val = (value_range or "").strip()
    if not val:
        return None

    inferred = _infer_metric_from_param(param)

    # 优先检测标准号
    if inferred == "standard_code" or _STD_PATTERN.search(val):
        m = _STD_PATTERN.search(val)
        if m:
            nb = _normalize_standard(m)
            return NormalizedBoundary(
                metric_key=nb.metric_key,
                standard_code=nb.standard_code,
                standard_family=nb.standard_family,
                standard_year=nb.standard_year,
                raw_parameter=param,
                raw_value=val,
            )

    parsers = [
        ("temperature_c", lambda bare: _parse_numeric_interval(
            val, "temperature_c", _TEMP_UNIT, _convert_temperature, "°C", allow_unitless=bare)),
        ("pressure_mpa", lambda bare: _parse_numeric_interval(
            val, "pressure_mpa", _PRESS_UNIT, _convert_pressure, "MPa", allow_unitless=bare)),
        ("concentration_ppm", lambda bare: _parse_numeric_interval(
            val, "concentration_ppm", _CONC_UNIT, _convert_concentration, "ppm", allow_unitless=bare)),
        ("velocity_ms", lambda bare: _parse_numeric_interval(
            val, "velocity_ms", _VEL_UNIT, _convert_velocity, "m/s", allow_unitless=bare)),
        ("ph", lambda bare: _parse_ph(val, allow_bare=bare)),
    ]

    # 如果参数名明确给出了物理量类型，优先匹配并允许无单位兜底
    if inferred:
        for key, fn in parsers:
            if key == inferred:
                res = fn(True)
                if res is not None:
                    return NormalizedBoundary(
                        metric_key=res.metric_key,
                        min_val=res.min_val,
                        max_val=res.max_val,
                        unit=res.unit,
                        raw_parameter=param,
                        raw_value=val,
                    )

    # 未指明参数名时，只根据显式单位解析（防止把无关数字误认成物理量）
    for _key, fn in parsers:
        res = fn(False)
        if res is not None:
            return NormalizedBoundary(
                metric_key=res.metric_key,
                min_val=res.min_val,
                max_val=res.max_val,
                unit=res.unit,
                raw_parameter=param,
                raw_value=val,
            )
    return None


def extract_query_conditions(query: str) -> list[NormalizedBoundary]:
    """从自然语言查询中确定性抽取显式工况约束（只抽带明确单位或标准号的约束）。"""
    q = (query or "").strip()
    if not q:
        return []

    found: list[NormalizedBoundary] = []

    # 1. 温度
    t = _parse_numeric_interval(q, "temperature_c", _TEMP_UNIT, _convert_temperature, "°C", allow_unitless=False)
    if t is not None:
        found.append(t)

    # 2. 压力
    p = _parse_numeric_interval(q, "pressure_mpa", _PRESS_UNIT, _convert_pressure, "MPa", allow_unitless=False)
    if p is not None:
        found.append(p)

    # 3. 浓度
    c = _parse_numeric_interval(q, "concentration_ppm", _CONC_UNIT, _convert_concentration, "ppm", allow_unitless=False)
    if c is not None:
        found.append(c)

    # 4. 流速
    v = _parse_numeric_interval(q, "velocity_ms", _VEL_UNIT, _convert_velocity, "m/s", allow_unitless=False)
    if v is not None:
        found.append(v)

    # 5. pH
    ph = _parse_ph(q, allow_bare=False)
    if ph is not None:
        found.append(ph)

    # 6. 标准号（可能出现多个标准号，逐条记录）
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
                nb = _normalize_standard(m)
                out.append(NormalizedBoundary(
                    metric_key="standard_code",
                    standard_code=nb.standard_code,
                    standard_family=nb.standard_family,
                    standard_year=nb.standard_year,
                    raw_parameter=param,
                    raw_value=val,
                ))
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
    lo = max(
        q_min if q_min is not None else -math.inf,
        c_min if c_min is not None else -math.inf,
    )
    hi = min(
        q_max if q_max is not None else math.inf,
        c_max if c_max is not None else math.inf,
    )
    return lo <= hi + _EPS


def check_boundary_compatibility(
    query_conditions: Iterable[NormalizedBoundary],
    card_conditions: Iterable[NormalizedBoundary],
) -> BoundaryCheckResult:
    """确定性工况兼容性校验（Conditional Gate）。

    规则：
    - 查询未包含显式工况，或卡片未约束该物理量 → 放行（不误杀）。
    - 同物理量（如 temperature_c / pressure_mpa / ph / concentration_ppm / velocity_ms）：
      若卡片在同一物理量下有多条条件，只要至少一条与查询区间相交即放行；全部无交集则判越界。
    - 标准号（standard_code）：同标准族但显式年份不同（如 GB/T 150-2024 vs GB/T 150-2011）
      判为版本越界。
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
            # 仅当同标准族且双方都声明了版本年份、但年份不一致时判冲突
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

        # 数值物理量区间相交校验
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
