"""模板办理条件评估引擎。

模板能否用于一笔业务，不看模板名称或合同类型的字面相似，而是读入业务的
实际交易事实（合同类型、地区、金额、签约方），逐条核对模板登记的适用规则。

每条规则的评估结果都保留：
- ``source_text``：适用规则的原文，供合同草稿与凭证定位复核；
- ``actual``：本次交易的实际事实；
- ``passed``：True 通过 / False 不匹配 / None 事实缺失（登记时再校验）；
- ``reason``：面向业务的适用原因或排除依据。
"""
from __future__ import annotations

import copy
import re
from typing import Any

# 大区 -> 常见省/市/别名。业务事实可能写“华北”也可能写“北京”，都要归并到大区。
REGION_ALIASES: dict[str, list[str]] = {
    "华北": [
        "华北", "华北地区", "华北区", "北京", "北京市", "天津", "天津市",
        "河北", "河北省", "石家庄", "唐山", "保定", "廊坊", "山西", "山西省",
        "太原", "大同", "内蒙古", "内蒙古自治区", "呼和浩特", "包头",
    ],
    "华东": [
        "华东", "华东地区", "华东区", "上海", "上海市", "江苏", "江苏省",
        "南京", "苏州", "无锡", "常州", "南通", "徐州", "浙江", "浙江省",
        "杭州", "宁波", "温州", "嘉兴", "安徽", "安徽省", "合肥", "芜湖",
        "福建", "福建省", "福州", "厦门", "泉州", "江西", "江西省", "南昌",
        "山东", "山东省", "济南", "青岛", "烟台",
    ],
    "华南": [
        "华南", "华南地区", "华南区", "广东", "广东省", "广州", "深圳",
        "珠海", "佛山", "东莞", "中山", "广西", "广西壮族自治区", "南宁",
        "柳州", "海南", "海南省", "海口", "三亚",
    ],
    "华中": [
        "华中", "华中地区", "华中区", "河南", "河南省", "郑州", "洛阳",
        "湖北", "湖北省", "武汉", "宜昌", "湖南", "湖南省", "长沙", "株洲",
    ],
    "西南": [
        "西南", "西南地区", "西南区", "重庆", "重庆市", "四川", "四川省",
        "成都", "绵阳", "德阳", "贵州", "贵州省", "贵阳", "遵义", "云南",
        "云南省", "昆明", "大理", "西藏", "西藏自治区", "拉萨",
    ],
    "西北": [
        "西北", "西北地区", "西北区", "陕西", "陕西省", "西安", "咸阳",
        "甘肃", "甘肃省", "兰州", "青海", "青海省", "西宁", "宁夏",
        "宁夏回族自治区", "银川", "新疆", "新疆维吾尔自治区", "乌鲁木齐",
    ],
}

REGION_CANON: dict[str, str] = {}
for _macro, _aliases in REGION_ALIASES.items():
    REGION_CANON[_macro] = _macro
    for _alias in _aliases:
        REGION_CANON[_alias] = _macro
REGION_CANON.update({"全国": "全国", "全国范围": "全国", "不限": "全国", "不限地区": "全国", "中国": "全国"})

# 交易事实字段的中文/英文别名，兼容检索表单与凭证快照两种入参。
FACT_ALIASES: dict[str, list[str]] = {
    "contract_type": ["contract_type", "contractType", "合同类型", "类型", "业务类型"],
    "region": [
        "region", "region_name", "area", "业务地区", "适用地区", "地区",
        "交付地区", "履行地区", "项目地区", "区域",
    ],
    "amount": [
        "amount", "contract_amount", "合同金额", "采购金额", "金额", "标的金额",
        "交易金额", "预算金额", "合同额",
    ],
    "party": [
        "party", "party_name", "sign_party", "签约方", "签约主体", "合同主体",
        "对方主体", "对方签约方", "供应商名称", "采购方", "客户名称",
    ],
    "contract_name": ["contract_name", "合同名称", "业务名称", "项目名称"],
}

FIELD_LABELS = {
    "contract_type": "合同类型",
    "region": "适用地区",
    "amount": "采购/合同金额",
    "party": "签约方",
}

_AMOUNT_CLEAN_RE = re.compile(r"[¥￥$,\s元人民币]")


def parse_amount(value: Any) -> float | None:
    """把 ``80万``、``600,000``、``800000元`` 等写法解析为元（float）。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    multiplier = 1.0
    if "亿" in text:
        multiplier = 100_000_000.0
    elif "万" in text or "w" in text.lower():
        multiplier = 10_000.0
    cleaned = _AMOUNT_CLEAN_RE.sub("", text.replace("亿", "").replace("万", "").replace("W", "").replace("w", ""))
    try:
        return float(cleaned) * multiplier
    except ValueError:
        match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
        return float(match.group(0)) * multiplier if match else None


def canonical_region(value: Any) -> str | None:
    """把地区写法归并为大区标准名（华北/华东/…/全国）。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text in REGION_CANON:
        return REGION_CANON[text]
    # 长别名优先，避免“北京”被短名误吞；这里按 key 长度降序做包含匹配。
    for key in sorted(REGION_CANON, key=len, reverse=True):
        if key and (key in text or text in key):
            return REGION_CANON[key]
    return text  # 无法归并时保留原文，比对阶段仍可做字面匹配


def region_matches(fact_region: Any, condition_regions: Any) -> bool:
    """业务地区是否落在模板登记的适用地区集合内。"""
    if not condition_regions:
        return True  # 未登记地区限制 => 不限地区
    if isinstance(condition_regions, str):
        condition_regions = [part for part in re.split(r"[、,，;/\s]+", condition_regions) if part]
    fact_raw = str(fact_region or "").strip()
    fact_canon = canonical_region(fact_region)
    for cond in condition_regions:
        cond_raw = str(cond).strip()
        if not cond_raw:
            continue
        cond_canon = canonical_region(cond_raw)
        if cond_canon == "全国":
            return True
        if fact_canon is not None and cond_canon is not None and fact_canon == cond_canon:
            return True
        # 归并失败时退回字面包含，兼容“华北区”对“华北”这类写法。
        if fact_raw and (fact_raw in cond_raw or cond_raw in fact_raw):
            return True
    return False


def normalize_facts(raw: dict[str, Any] | None) -> dict[str, Any]:
    """把检索/登记入参归一化为评估事实，保留原始写法与可序列化结果。"""
    raw = raw or {}
    normalized: dict[str, Any] = {
        "contract_type": None,
        "region": None,
        "region_canon": None,
        "amount": None,
        "amount_text": None,
        "party": None,
        "contract_name": None,
    }
    for target, aliases in FACT_ALIASES.items():
        for key in aliases:
            if key in raw and raw[key] not in (None, ""):
                value = raw[key]
                if target == "amount":
                    normalized["amount_text"] = str(value)
                    normalized["amount"] = parse_amount(value)
                elif target == "region":
                    normalized["region"] = str(value).strip()
                    normalized["region_canon"] = canonical_region(value)
                elif target in ("contract_type", "party", "contract_name"):
                    normalized[target] = str(value).strip()
                break
    return normalized


def _split_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [part.strip() for part in re.split(r"[、,，;/\n]+", str(value)) if part.strip()]


def format_amount(value: Any) -> str:
    amount = parse_amount(value)
    if amount is None:
        return "未约定"
    if amount == int(amount):
        return f"{int(amount):,}"
    return f"{amount:,.2f}"


_CN_DIGITS = "零壹贰叁肆伍陆柒捌玖"
_CN_UNITS = ["", "拾", "佰", "仟"]
_CN_BIG_UNITS = ["", "万", "亿", "万亿"]


def cn_upper_amount(value: Any) -> str:
    """把元金额转为中文大写（如 600000 -> 陆拾万元整），用于规则原文渲染。"""
    amount = parse_amount(value)
    if amount is None:
        return ""
    total = int(round(amount))
    if total == 0:
        return "零元整"
    integer_part = total
    groups: list[int] = []
    while integer_part > 0:
        groups.append(integer_part % 10000)
        integer_part //= 10000

    def four_digits(num: int) -> str:
        text = ""
        zero_pending = False
        for pos in range(3, -1, -1):
            digit = (num // (10 ** pos)) % 10
            if digit == 0:
                zero_pending = bool(text)
            else:
                if zero_pending:
                    text += "零"
                    zero_pending = False
                text += _CN_DIGITS[digit] + _CN_UNITS[pos]
        return text

    parts: list[str] = []
    for index in range(len(groups) - 1, -1, -1):
        group = groups[index]
        if group == 0:
            if parts and not parts[-1].endswith("零"):
                parts.append("零")
            continue
        parts.append(four_digits(group) + _CN_BIG_UNITS[index])
    result = "".join(parts).rstrip("零")
    return result + "元整"


def build_default_rules(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """模板没有显式 rules 时，按顶层条件字段合成带原文的规则。"""
    rules: list[dict[str, Any]] = []
    ctypes = _split_list(spec.get("contract_types")) or _split_list(spec.get("contract_type"))
    if ctypes:
        rules.append({
            "code": "TYPE", "name": "合同类型", "field": "contract_type", "operator": "in",
            "value": ctypes,
            "source_text": f"本模板适用于{'、'.join(ctypes)}类合同的办理。",
        })
    regions = _split_list(spec.get("regions"))
    if regions:
        rules.append({
            "code": "REGION", "name": "适用地区", "field": "region", "operator": "region_in",
            "value": regions,
            "source_text": f"本模板仅适用于{'、'.join(regions)}地区的业务，其他地区不得选用。",
        })
    cap = spec.get("amount_max")
    if cap is not None and str(cap) != "":
        rules.append({
            "code": "CAP", "name": "采购上限", "field": "amount", "operator": "<=",
            "value": parse_amount(cap),
            "source_text": f"单笔合同金额不得超过人民币{format_amount(cap)}元（采购上限）。",
        })
    parties = _split_list(spec.get("open_parties"))
    if parties:
        rules.append({
            "code": "PARTY", "name": "签约方开放", "field": "party", "operator": "in",
            "value": parties,
            "source_text": f"本模板仅对签约方「{'、'.join(parties)}」开放，不得借用其他签约方留存的凭证。",
        })
    return rules


def get_condition_spec(template: dict[str, Any]) -> dict[str, Any]:
    """取模板的办理条件规格；兼容结构化 ``适用条件`` 与顶层中文字段。"""
    spec = template.get("适用条件")
    if isinstance(spec, dict) and spec:
        result = copy.deepcopy(spec)
        result.setdefault("rules", [])
        return result
    spec: dict[str, Any] = {}
    if template.get("合同类型"):
        spec["contract_types"] = _split_list(template.get("合同类型"))
    if template.get("适用地区"):
        spec["regions"] = _split_list(template.get("适用地区"))
    for key in ("采购上限", "额度上限", "金额上限", "合同金额上限"):
        if template.get(key) not in (None, ""):
            spec["amount_max"] = parse_amount(template.get(key))
            break
    if template.get("开放签约方"):
        spec["open_parties"] = _split_list(template.get("开放签约方"))
    spec["rules"] = build_default_rules(spec)
    return spec


def _compare(actual: Any, operator: str, expected: Any) -> bool:
    if operator in ("in", "eq", "=", "=="):
        if isinstance(expected, (list, tuple)):
            return str(actual).strip() in [str(v).strip() for v in expected]
        return str(actual).strip() == str(expected).strip()
    if operator in ("contains", "like"):
        return str(expected) in str(actual) or str(actual) in str(expected)
    if operator == "region_in":
        return region_matches(actual, expected)
    if operator in ("<=", "le", "不超过", "上限"):
        return parse_amount(actual) is not None and parse_amount(actual) <= parse_amount(expected)
    if operator in (">=", "ge", "不低于"):
        return parse_amount(actual) is not None and parse_amount(actual) >= parse_amount(expected)
    if operator in ("<", "lt"):
        return parse_amount(actual) is not None and parse_amount(actual) < parse_amount(expected)
    if operator in (">", "gt"):
        return parse_amount(actual) is not None and parse_amount(actual) > parse_amount(expected)
    if operator == "between" and isinstance(expected, (list, tuple)) and len(expected) == 2:
        low, high = parse_amount(expected[0]), parse_amount(expected[1])
        value = parse_amount(actual)
        return value is not None and (low is None or value >= low) and (high is None or value <= high)
    # 未知操作符退化为字面相等，避免静默放行。
    return str(actual).strip() == str(expected).strip()


def _rule_actual_display(field: str, facts: dict[str, Any]) -> Any:
    if field == "amount":
        return facts.get("amount") if facts.get("amount") is not None else facts.get("amount_text")
    return facts.get(field)


def evaluate_rule(rule: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    """评估单条规则，返回带原文与排除依据的结果。"""
    field = rule.get("field") or rule.get("字段") or ""
    operator = rule.get("operator") or rule.get("操作符") or "in"
    expected = rule.get("value", rule.get("值"))
    source_text = rule.get("source_text") or rule.get("原文") or rule.get("rule_text") or ""
    name = rule.get("name") or rule.get("规则名称") or FIELD_LABELS.get(field, field or "适用条件")
    actual = _rule_actual_display(field, facts)

    result = {
        "code": rule.get("code") or rule.get("规则编号") or field,
        "name": name,
        "field": field,
        "operator": operator,
        "value": expected,
        "source_text": source_text,
        "actual": actual,
        "passed": None,
        "reason": "",
    }

    fact_missing = (
        actual is None or actual == ""
        or (field == "amount" and facts.get("amount") is None and not facts.get("amount_text"))
    )
    if fact_missing:
        result["passed"] = None
        result["reason"] = f"「{name}」缺少实际交易事实，本次检索未校验；签发/登记时按实际数据复核。"
        return result

    try:
        passed = _compare(actual, operator, expected)
    except (TypeError, ValueError):
        passed = False

    result["passed"] = bool(passed)
    if passed:
        result["reason"] = _pass_reason(field, operator, expected, facts, actual)
    else:
        result["reason"] = _fail_reason(field, operator, expected, facts, actual, source_text)
    return result


def _fmt_fact(field: str, facts: dict[str, Any], actual: Any) -> str:
    if field == "amount":
        amount = facts.get("amount")
        return f"人民币{format_amount(amount if amount is not None else actual)}元"
    return str(actual)


def _fmt_expected(field: str, operator: str, expected: Any) -> str:
    if field == "amount":
        if operator in (">=", "ge", "不低于"):
            return f"不低于人民币{format_amount(expected)}元"
        if operator in ("<", "lt"):
            return f"低于人民币{format_amount(expected)}元"
        if operator in (">", "gt"):
            return f"高于人民币{format_amount(expected)}元"
        return f"不超过人民币{format_amount(expected)}元"
    if field == "region" or operator == "region_in":
        values = expected if isinstance(expected, (list, tuple)) else [expected]
        return "、".join(str(v) for v in values)
    if isinstance(expected, (list, tuple)):
        return "、".join(str(v) for v in expected)
    return str(expected)


def _pass_reason(field: str, operator: str, expected: Any, facts: dict[str, Any], actual: Any) -> str:
    label = FIELD_LABELS.get(field, field)
    actual_text = _fmt_fact(field, facts, actual)
    expected_text = _fmt_expected(field, operator, expected)
    if field == "region" or operator == "region_in":
        return f"地区匹配：业务地区「{facts.get('region')}」属于模板适用地区（{expected_text}）。"
    if field == "amount":
        return f"额度匹配：实际合同金额{actual_text}，满足采购上限要求（{expected_text}）。"
    if field == "party":
        return f"签约方开放：「{actual}」在模板开放签约方名单（{expected_text}）内。"
    if field == "contract_type":
        return f"合同类型匹配：实际类型「{actual}」属于模板适用类型（{expected_text}）。"
    return f"{label}匹配：实际值「{actual_text}」满足条件「{expected_text}」。"


def _fail_reason(field: str, operator: str, expected: Any, facts: dict[str, Any], actual: Any, source_text: str) -> str:
    label = FIELD_LABELS.get(field, field)
    actual_text = _fmt_fact(field, facts, actual)
    expected_text = _fmt_expected(field, operator, expected)
    if field == "region" or operator == "region_in":
        return (
            f"地区不匹配，排除该模板：业务地区「{facts.get('region')}」（归并大区：{facts.get('region_canon') or '未知'}）"
            f"不在模板指定适用地区「{expected_text}」范围内。"
        )
    if field == "amount":
        direction = "高于" if operator in ("<=", "le", "不超过", "上限") else "不满足"
        return (
            f"额度不匹配，排除该模板：实际合同金额{actual_text}{direction}模板{label}「{expected_text}」，"
            f"超出部分不得通过本模板办理。"
        )
    if field == "party":
        return (
            f"签约方不开放，排除该模板：当前签约主体「{actual}」不在模板开放名单「{expected_text}」内；"
            f"不能借用其他签约方留下的适用凭证。"
        )
    if field == "contract_type":
        return f"合同类型不匹配，排除该模板：实际类型「{actual}」不属于模板适用类型「{expected_text}」。"
    return f"{label}不匹配，排除该模板：实际值「{actual_text}」不满足条件「{expected_text}」。"


def evaluate_template(template: dict[str, Any], facts_raw: dict[str, Any] | None) -> dict[str, Any]:
    """对单个模板执行全部办理条件评估，返回完整评估结论。"""
    facts = normalize_facts(facts_raw)
    spec = get_condition_spec(template)
    rules = [evaluate_rule(rule, facts) for rule in spec.get("rules", [])]

    failed = [rule for rule in rules if rule["passed"] is False]
    pending = [rule for rule in rules if rule["passed"] is None]
    passed = [rule for rule in rules if rule["passed"] is True]
    active = template.get("status") == "已确认" and not template.get("abnormal")

    reasons = [rule["reason"] for rule in passed]
    exclusion_reasons = [rule["reason"] for rule in failed]
    pending_reasons = [rule["reason"] for rule in pending]

    # 已启用是候选前提；条件层面：任一硬规则不通过即不可用。
    eligible = active and not failed
    return {
        "template_id": template.get("id"),
        "template_name": template.get("模板名称", ""),
        "contract_type": template.get("合同类型", ""),
        "version": template.get("版本号") or template.get("生效版本") or "",
        "status": template.get("status", ""),
        "active": active,
        "owner": template.get("负责人", ""),
        "registration_no": template.get("登记编号", ""),
        "facts": facts,
        "spec": spec,
        "rules": rules,
        "passed_rules": passed,
        "failed_rules": failed,
        "pending_rules": pending,
        "reasons": reasons,
        "exclusion_reasons": exclusion_reasons,
        "pending_reasons": pending_reasons,
        "eligible": eligible,
        "fully_verified": active and not failed and not pending,
        "rule_texts": [
            {"code": r["code"], "name": r["name"], "source_text": r["source_text"]}
            for r in rules if r.get("source_text")
        ],
        # 保留模板原始字段（中文键、id、条件规格等），评估结果可直接当模板行使用。
        "template": template,
        **{key: value for key, value in template.items() if key not in ("status",)},
    }


def evaluate_snapshot_rules(snapshot_rules: list[dict[str, Any]], facts_raw: dict[str, Any]) -> list[dict[str, Any]]:
    """用提交时的实际事实重新评估凭证快照中的规则（绑定版本的条件原文不变）。"""
    facts = normalize_facts(facts_raw)
    return [evaluate_rule(rule, facts) for rule in snapshot_rules or []]


def condition_signature(spec: dict[str, Any]) -> str:
    """条件规格指纹：规则的字段/操作符/期望值/原文任一变化都会改变指纹。"""
    rules = []
    for rule in spec.get("rules", []):
        rules.append({
            "code": rule.get("code"),
            "field": rule.get("field"),
            "operator": rule.get("operator"),
            "value": rule.get("value"),
            "source_text": rule.get("source_text"),
        })
    return json_dumps(rules)


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def diff_rule_sets(bound_rules: list[dict[str, Any]], current_rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """比对凭证绑定版本与模板当前版本的规则差异，生成负责人调整明细。"""
    current_by_code = {str(r.get("code") or r.get("field")): r for r in current_rules}
    changes: list[dict[str, Any]] = []
    for bound in bound_rules or []:
        code = str(bound.get("code") or bound.get("field"))
        current = current_by_code.get(code)
        if current is None:
            changes.append({
                "code": code, "name": bound.get("name", code), "field": bound.get("field"),
                "label": bound.get("name", code),
                "before": bound.get("value"), "after": None,
                "before_text": bound.get("source_text", ""), "after_text": "",
                "change": "规则已删除",
            })
            continue
        if (
            json_dumps(bound.get("value")) != json_dumps(current.get("value"))
            or str(bound.get("source_text", "")) != str(current.get("source_text", ""))
        ):
            changes.append({
                "code": code,
                "name": current.get("name") or bound.get("name") or code,
                "field": current.get("field") or bound.get("field"),
                "label": current.get("name") or bound.get("name") or code,
                "before": bound.get("value"),
                "after": current.get("value"),
                "before_text": bound.get("source_text", ""),
                "after_text": current.get("source_text", ""),
                "change": "条件已调整",
            })
    return changes


def bump_version(version: str | None) -> str:
    """v1.0 -> v1.1；无法解析时追加 .1。"""
    text = str(version or "").strip()
    match = re.search(r"v?(\d+)\.(\d+)$", text)
    if match:
        return f"v{match.group(1)}.{int(match.group(2)) + 1}"
    match_major = re.search(r"v?(\d+)$", text)
    if match_major:
        return f"v{match_major.group(1)}.1"
    return f"{text or 'v1'}.1"
