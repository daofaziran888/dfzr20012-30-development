"""模板管理领域服务：模板启用、版本管理、按合同办理条件检索、条件变更留痕，
以及基于模板/适用凭证创建合同的支持。"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.template_conditions import (
    bump_version,
    cn_upper_amount,
    evaluate_template,
    format_amount,
    get_condition_spec,
    normalize_facts,
    parse_amount,
)
from app.store import store

import re


def clause_prefix(old_text: str, fallback: str) -> str:
    """复用旧规则原文的条款编号与引导语，如「第2条 采购上限：」。"""
    match = re.match(r"^\s*(第[0-9一二三四五六七八九十百]+条[^：:]{0,20}[：:])", str(old_text or ""))
    return match.group(1) if match else f"{fallback}："


class TemplateService(BaseModuleService):
    MODULE = "template"
    ENTITY = "模板"
    OPERATION_TERM = "启用模板"
    LIST_FIELDS = [
        "模板名称", "合同类型", "版本号", "更新日期", "登记编号", "负责人",
        "生效版本", "适用地区", "采购上限", "开放签约方", "备注说明",
    ]
    REQUIRED_FIELDS = ["模板名称", "合同类型", "版本号"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"启用模板": "已确认", "确认启用": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def get_active_templates(self) -> list[dict[str, Any]]:
        """获取所有已启用的有效模板（状态为已确认且非异常）。"""
        rows = store.rows(self.MODULE)
        return [
            row for row in rows
            if row.get("status") == "已确认" and not row.get("abnormal")
        ]

    def get_template_by_type(self, contract_type: str) -> list[dict[str, Any]]:
        """根据合同类型获取模板（旧检索方式：仅按合同类型+启用状态）。"""
        rows = store.rows(self.MODULE)
        return [
            row for row in rows
            if contract_type in str(row.get("合同类型", ""))
            and row.get("status") == "已确认"
        ]

    # ------------------------------------------------------------------
    # 按合同办理条件检索可用模板（地区 / 额度 / 签约方等实际交易事实）
    # ------------------------------------------------------------------
    def search_applicable(self, conditions: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        """按办理条件检索模板并逐条评估适用性。

        返回 ``candidates``（同类已启用模板的完整评估，含排除依据）与
        ``usable``（全部硬规则通过、可签发凭证的模板）。不匹配的模板不会
        被伪装成可用结果。
        """
        raw: dict[str, Any] = dict(conditions or {})
        raw.update({k: v for k, v in kwargs.items() if v is not None})
        facts = normalize_facts(raw)

        contract_type = facts.get("contract_type")
        candidates: list[dict[str, Any]] = []
        for template in self.get_active_templates():
            if contract_type and not self._type_matches(template, contract_type):
                continue
            candidates.append(evaluate_template(template, facts))

        usable = [item for item in candidates if item["eligible"]]
        return {
            "ok": True,
            "facts": facts,
            "total_candidates": len(candidates),
            "usable_count": len(usable),
            "candidates": candidates,
            "usable": usable,
            "items": candidates,
            "message": self._search_message(facts, candidates, usable),
        }

    # 直观别名，便于不同调用方按领域语言引用。
    def search_by_conditions(self, conditions: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        return self.search_applicable(conditions, **kwargs)

    def search_by_condition(self, conditions: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        return self.search_applicable(conditions, **kwargs)

    def query_applicable_templates(self, conditions: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        return self.search_applicable(conditions, **kwargs)

    def search_usable_templates(self, conditions: dict[str, Any] | None = None, **kwargs: Any) -> list[dict[str, Any]]:
        return self.search_applicable(conditions, **kwargs)["usable"]

    def find_usable_templates(
        self, region: str | None = None, amount: Any = None,
        contract_type: str | None = None, party: str | None = None,
    ) -> list[dict[str, Any]]:
        """只返回当前事实下真正可用的模板评估结果。"""
        report = self.search_applicable(
            contract_type=contract_type, region=region, amount=amount, party=party)
        return report["usable"]

    # 旧名保留
    find_applicable_templates = find_usable_templates

    def evaluate(self, template_id: int, facts: dict[str, Any]) -> dict[str, Any] | None:
        template = store.find(self.MODULE, template_id)
        if template is None:
            return None
        return evaluate_template(template, facts)

    @staticmethod
    def _type_matches(template: dict[str, Any], contract_type: str) -> bool:
        expected = str(contract_type).strip()
        actual = str(template.get("合同类型", ""))
        if expected in actual or actual in expected:
            return True
        spec = template.get("适用条件")
        if isinstance(spec, dict):
            for ctype in spec.get("contract_types", []) or []:
                if expected in str(ctype) or str(ctype) in expected:
                    return True
        return False

    @staticmethod
    def _search_message(facts: dict[str, Any], candidates: list[dict[str, Any]], usable: list[dict[str, Any]]) -> str:
        scope = f"{facts.get('contract_type') or '全部合同类型'} / {facts.get('region') or '不限地区'} / " \
                f"{format_amount(facts.get('amount')) if facts.get('amount') is not None else (facts.get('amount_text') or '不限金额')}"
        if not candidates:
            return f"按「{scope}」未检索到已启用的同类模板。"
        if usable:
            names = "、".join(f"「{item['template_name']}」({item['version']})" for item in usable)
            return f"按「{scope}」检索到 {len(candidates)} 份同类模板，其中 {len(usable)} 份满足办理条件：{names}。"
        excluded = "；".join(
            f"「{item['template_name']}」排除：{'；'.join(item['exclusion_reasons']) or '条件未通过'}"
            for item in candidates
        )
        return f"按「{scope}」检索到 {len(candidates)} 份同类模板，但没有模板满足全部办理条件。{excluded}"

    # ------------------------------------------------------------------
    # 负责人变更模板办理条件（额度/地区/签约方），版本号递增并留痕
    # ------------------------------------------------------------------
    def update_template_conditions(
        self,
        template_id: int,
        changes: dict[str, Any] | None = None,
        *,
        actor: str = "模板负责人",
        reason: str = "",
        **flat_changes: Any,
    ) -> dict[str, Any]:
        """更新模板适用条件；条件规则原文与版本号同步变更，旧版本写入版本历史。"""
        changes = dict(changes or {})
        changes.update({k: v for k, v in flat_changes.items() if v is not None})
        if not changes:
            return {"ok": False, "message": "没有需要更新的条件字段。", "template": None}

        with store.edit(self.MODULE):
            template = store.find(self.MODULE, template_id)
            if template is None:
                return {"ok": False, "message": f"模板 {template_id} 不存在。", "template": None}

            spec = get_condition_spec(template)
            old_version = str(template.get("版本号") or template.get("生效版本") or "v1.0")
            change_records: list[dict[str, Any]] = []

            def record(field_label: str, code: str, before: Any, after: Any,
                       before_text: str, after_text: str) -> None:
                change_records.append({
                    "字段": field_label, "code": code, "before": before, "after": after,
                    "before_text": before_text, "after_text": after_text,
                })

            # 额度 / 采购上限
            cap_change = self._pick_change(changes, ("采购上限", "额度上限", "金额上限", "合同金额上限", "amount_max", "cap"))
            if cap_change is not None:
                old_cap = spec.get("amount_max")
                new_cap = parse_amount(cap_change) if not isinstance(cap_change, (int, float)) else float(cap_change)
                old_rule = self._find_rule(spec, "amount")
                before_text = old_rule.get("source_text", "") if old_rule else ""
                spec["amount_max"] = new_cap
                template["采购上限"] = new_cap
                prefix = clause_prefix(before_text, "采购上限")
                new_text = (
                    f"{prefix}单笔采购合同金额不得超过人民币{format_amount(new_cap)}元"
                    f"（大写：{cn_upper_amount(new_cap)}）；超过上限的业务须先完成额度调整与审批。"
                )
                if old_rule is not None:
                    old_rule["value"] = new_cap
                    old_rule["source_text"] = new_text
                else:
                    spec.setdefault("rules", []).append({
                        "code": "CAP", "name": "采购上限", "field": "amount", "operator": "<=",
                        "value": new_cap, "source_text": new_text,
                    })
                record("采购上限", "TPL-CAP", old_cap, new_cap, before_text, new_text)

            # 适用地区
            region_change = self._pick_change(changes, ("适用地区", "地区", "regions", "region"))
            if region_change is not None:
                new_regions = region_change if isinstance(region_change, list) else [
                    part.strip() for part in str(region_change).replace("，", "、").split("、") if part.strip()
                ]
                old_regions = spec.get("regions", [])
                old_rule = self._find_rule(spec, "region")
                before_text = old_rule.get("source_text", "") if old_rule else ""
                spec["regions"] = new_regions
                template["适用地区"] = "、".join(new_regions)
                prefix = clause_prefix(before_text, "适用地区")
                new_text = f"{prefix}本模板仅适用于{'、'.join(new_regions)}地区的业务，其他地区不得选用。"
                if old_rule is not None:
                    old_rule["value"] = new_regions
                    old_rule["source_text"] = new_text
                record("适用地区", "TPL-REGION", old_regions, new_regions, before_text, new_text)

            # 开放签约方
            party_change = self._pick_change(changes, ("开放签约方", "签约方名单", "open_parties", "parties"))
            if party_change is not None:
                new_parties = party_change if isinstance(party_change, list) else [
                    part.strip() for part in str(party_change).replace("，", "、").split("、") if part.strip()
                ]
                old_parties = spec.get("open_parties", [])
                old_rule = self._find_rule(spec, "party")
                before_text = old_rule.get("source_text", "") if old_rule else ""
                spec["open_parties"] = new_parties
                template["开放签约方"] = "、".join(new_parties)
                prefix = clause_prefix(before_text, "签约方开放")
                new_text = f"{prefix}本模板仅对签约方「{'、'.join(new_parties)}」开放，不得借用其他签约方留存的凭证。"
                if old_rule is not None:
                    old_rule["value"] = new_parties
                    old_rule["source_text"] = new_text
                record("签约方开放", "TPL-PARTY", old_parties, new_parties, before_text, new_text)

            template["适用条件"] = spec
            new_version = bump_version(old_version)
            template["版本号"] = new_version
            template["生效版本"] = new_version
            template["更新日期"] = datetime.now().strftime("%Y-%m-%d")

            history_records = []
            for item in change_records:
                history_records.append({
                    "模板ID": template_id,
                    "模板名称": template.get("模板名称", ""),
                    "原版本号": old_version,
                    "版本号": new_version,
                    "变更字段": item["字段"],
                    "变更前": item["before"],
                    "变更后": item["after"],
                    "变更前原文": item["before_text"],
                    "变更后原文": item["after_text"],
                    "操作人": actor or template.get("负责人", "模板负责人"),
                    "变更时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "原因": reason or "负责人调整模板办理条件",
                    "status": "已记录", "pending": False, "abnormal": False,
                })

        # 版本历史写入独立模块（避免跨模块嵌套写事务）。
        from app.services.template_version import TemplateVersionService

        version_svc = TemplateVersionService()
        saved_history = [version_svc.add_history(record) for record in history_records]

        return {
            "ok": True,
            "message": f"模板「{template.get('模板名称')}」条件已更新，版本 {old_version} -> {new_version}，"
                       f"共记录 {len(saved_history)} 条版本变更。",
            "template": store.find(self.MODULE, template_id),
            "old_version": old_version,
            "new_version": new_version,
            "changes": change_records,
            "history": saved_history,
        }

    def update_purchase_cap(self, template_id: int, cap: Any, *, actor: str = "模板负责人",
                            reason: str = "采购上限调整") -> dict[str, Any]:
        """负责人调整采购上限的便捷方法（如 80 万业务后把上限改为 60 万）。"""
        return self.update_template_conditions(
            template_id, {"采购上限": cap}, actor=actor, reason=reason)

    # 语义别名
    change_quota = update_purchase_cap
    update_quota = update_purchase_cap

    @staticmethod
    def _pick_change(changes: dict[str, Any], keys: tuple[str, ...]) -> Any:
        for key in keys:
            if key in changes and changes[key] is not None:
                return changes[key]
        return None

    @staticmethod
    def _find_rule(spec: dict[str, Any], field: str) -> dict[str, Any] | None:
        for rule in spec.get("rules", []):
            if rule.get("field") == field:
                return rule
        return None

    # ------------------------------------------------------------------
    # 依据复核：模板当前规则原文 + 版本变更历史
    # ------------------------------------------------------------------
    def get_evidence(self, template_id: int) -> dict[str, Any] | None:
        template = store.find(self.MODULE, template_id)
        if template is None:
            return None
        from app.services.template_version import TemplateVersionService

        history = TemplateVersionService().list_for_template(template_id)
        spec = get_condition_spec(template)
        return {
            "template": template,
            "current_version": template.get("版本号") or template.get("生效版本"),
            "current_rules": [
                {
                    "code": rule.get("code"),
                    "name": rule.get("name"),
                    "field": rule.get("field"),
                    "operator": rule.get("operator"),
                    "value": rule.get("value"),
                    "source_text": rule.get("source_text") or "",
                }
                for rule in spec.get("rules", [])
            ],
            "version_history": history,
        }

    def get_version_history(self, template_id: int | None = None) -> list[dict[str, Any]]:
        from app.services.template_version import TemplateVersionService

        svc = TemplateVersionService()
        if template_id is None:
            return store.rows("template_version")
        return svc.list_for_template(template_id)

    # ------------------------------------------------------------------
    # 旧链路：直接基于模板创建合同（保持既有测试与接口可用）
    # ------------------------------------------------------------------
    def create_contract_from_template(
        self, template_id: int, contract_name: str, party: str, amount: float
    ) -> dict[str, Any] | None:
        """基于模板创建合同实例（旧链路：模板直接生成已确认合同）。"""
        from app.services.contract import ContractService

        tmpl = store.find(self.MODULE, template_id)
        if tmpl is None or tmpl.get("status") != "已确认":
            return None

        contract_svc = ContractService()
        return contract_svc.create_from_template(template_id, contract_name, party, amount)

    # ------------------------------------------------------------------
    # 模板适用凭证：从模板服务直接发起签发/消费（委托凭证领域服务）
    # ------------------------------------------------------------------
    def issue_applicability_credential(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """为检索选中的模板签发适用凭证（见 TemplateCredentialService.issue_credential）。"""
        from app.services.template_credential import TemplateCredentialService

        return TemplateCredentialService().issue_credential(*args, **kwargs)

    def consume_applicability_credential(self, credential_ref: Any, values: dict[str, Any],
                                          **kwargs: Any) -> dict[str, Any]:
        """消费适用凭证并创建合同草稿（见 TemplateCredentialService.consume_credential）。"""
        from app.services.template_credential import TemplateCredentialService

        return TemplateCredentialService().consume_credential(credential_ref, values, **kwargs)
