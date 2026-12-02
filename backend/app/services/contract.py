"""合同登记领域服务：支持基于模板创建、凭模板适用凭证创建草稿，
并与条款扫描和版本比对联动。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ContractService(BaseModuleService):
    MODULE = "contract"
    ENTITY = "合同"
    OPERATION_TERM = "登记合同"
    LIST_FIELDS = [
        "合同名称", "签约主体", "合同金额", "签署日期", "登记编号", "负责人",
        "生效版本", "备注说明", "基于模板", "业务地区", "凭证编号",
        "模板版本", "适用规则原文",
    ]
    REQUIRED_FIELDS = ["合同名称", "签约主体", "合同金额"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记合同": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is None:
            return None, missing

        # 如果指定了模板ID，从模板复制字段
        template_id = values.get("基于模板")
        if template_id:
            template_rows = store.rows("template")
            for tmpl in template_rows:
                if str(tmpl.get("id")) == str(template_id):
                    entry["模板名称"] = tmpl.get("模板名称", "")
                    entry["备注说明"] = f"基于模板「{tmpl.get('模板名称', '')}」创建"
                    break

        # 基于模板的合同标记为已确认（旧链路保持原行为）
        if template_id:
            entry["status"] = "已确认"
            entry["pending"] = False

        return entry, []

    def create_from_template(self, template_id: int, contract_name: str, party: str, amount: float) -> dict[str, Any] | None:
        """从模板创建合同（旧链路：直接生成已确认合同）。"""
        tmpl = store.find("template", template_id)
        if tmpl is None:
            return None
        values = {
            "合同名称": contract_name,
            "签约主体": party,
            "合同金额": amount,
            "基于模板": str(template_id),
        }
        entry_result, missing = self.create_entry(values)
        if entry_result is None:
            return None
        return entry_result

    def create_applicability_draft(self, values: dict[str, Any], basis: dict[str, Any]) -> dict[str, Any] | None:
        """凭模板适用凭证创建合同**草稿**。

        草稿绑定凭证实际评估的模板版本，并把该版本的适用规则原文、交易事实、
        评估结论作为 ``适用依据`` 一并持久化；模板字段日后变更时，仍可凭
        草稿内快照与模板版本历史复核办理依据。
        """
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None

        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            entry_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            entry: dict[str, Any] = {
                "id": entry_id,
                "status": "草稿",
                "pending": True,
                "abnormal": False,
            }
            # 业务录入字段原样保留（金额保留数值），重试场景下录入不丢失。
            for field in self.LIST_FIELDS:
                if field in values and values.get(field) is not None:
                    entry[field] = values.get(field)
            entry.setdefault("合同名称", str(values.get("合同名称", "")).strip())
            entry.setdefault("签约主体", str(values.get("签约主体", "")).strip())
            amount = values.get("合同金额")
            if isinstance(amount, str):
                from app.services.template_conditions import parse_amount

                entry["合同金额"] = parse_amount(amount) or amount
            else:
                entry["合同金额"] = amount

            rule_texts = [
                str(rule.get("source_text", ""))
                for rule in basis.get("适用规则", [])
                if isinstance(rule, dict) and rule.get("source_text")
            ]
            entry["登记编号"] = values.get("登记编号") or f"CONT-{entry_id:04d}"
            entry["负责人"] = values.get("负责人") or basis.get("评估人") or "业务人员"
            entry["签署日期"] = values.get("签署日期") or ""
            entry["业务地区"] = values.get("业务地区") or (basis.get("交易事实") or {}).get("region") or ""
            entry["凭证编号"] = basis.get("凭证编号", "")
            entry["凭证ID"] = basis.get("凭证ID")
            entry["模板ID"] = basis.get("模板ID")
            entry["模板名称"] = basis.get("模板名称", "")
            entry["模板版本"] = basis.get("绑定模板版本", "")
            entry["生效版本"] = basis.get("绑定模板版本", "")
            entry["适用规则原文"] = "\n".join(rule_texts)
            entry["适用依据"] = basis
            entry["备注说明"] = values.get("备注说明") or (
                f"凭{basis.get('凭证编号')}按模板「{basis.get('模板名称')}」"
                f"（{basis.get('绑定模板版本')}）适用评估创建的合同草稿"
            )
            rows.append(entry)
            return dict(entry)

    def get_applicability_basis(self, contract_id: int) -> dict[str, Any] | None:
        """打开合同草稿时定位适用规则原文与版本依据。"""
        entry = store.find(self.MODULE, contract_id)
        if entry is None:
            return None
        basis = entry.get("适用依据") or {}
        template_id = entry.get("模板ID") or basis.get("模板ID")
        evidence = None
        if template_id is not None:
            from app.services.template import TemplateService

            evidence = TemplateService().get_evidence(int(template_id))
        return {
            "contract": entry,
            "basis": basis,
            "rule_texts": entry.get("适用规则原文", ""),
            "bound_version": entry.get("模板版本") or basis.get("绑定模板版本", ""),
            "template_evidence": evidence,
        }

    # 与 compare 联动：返回当前合同的版本信息供比对
    def get_contract_versions(self) -> list[dict[str, Any]]:
        """返回所有已确认合同的版本列表，供版本比对模块使用。"""
        rows = store.rows(self.MODULE)
        return [
            {"id": row["id"], "name": row.get("合同名称", ""), "party": row.get("签约主体", ""),
             "version": row.get("生效版本", ""), "date": row.get("签署日期", "")}
            for row in rows if row.get("status") == "已确认"
        ]
