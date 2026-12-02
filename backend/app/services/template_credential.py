"""模板适用凭证领域服务。

凭证是一次“按实际交易事实检索模板”的固化结果：

- 签发时重新评估模板当前办理条件，仅对全部硬规则通过的模板签发；
- 凭证绑定**实际评估的模板版本**与该版本的规则原文快照、交易事实快照；
- 合同登记消费凭证时，用合同录入的实际事实复核凭证绑定版本的规则，
  并校验签约方一致/开放，杜绝借用另一方凭证；
- 模板条件事后变更只产生版本漂移提示：默认策略下业务确认后仍按
  凭证绑定的评估版本创建草稿，草稿依据永久可复核；严格策略下则按
  模板当前条件重新校验，额度/地区不匹配一律拒绝。
"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.template_conditions import (
    condition_signature,
    diff_rule_sets,
    evaluate_template,
    evaluate_snapshot_rules,
    format_amount,
    normalize_facts,
)
from app.store import store


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class TemplateCredentialService(BaseModuleService):
    MODULE = "template_credential"
    ENTITY = "模板适用凭证"
    OPERATION_TERM = "签发凭证"
    LIST_FIELDS = [
        "凭证编号", "模板名称", "模板版本", "合同类型", "业务地区", "合同金额",
        "签约方", "状态", "签发人", "签发时间", "关联合同", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["凭证编号"]
    STATUS_ORDER = ["有效", "已消费", "已失效"]
    ACTION_RULES = {"作废凭证": "已失效", "确认失效": "已失效"}
    NEGATIVE_ACTIONS = []

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def find_credential(self, ref: Any) -> dict[str, Any] | None:
        """按主键 id 或凭证编号（CRED-0001）定位凭证。"""
        if ref is None:
            return None
        text = str(ref).strip()
        rows = store.rows(self.MODULE)
        if text.isdigit():
            hit = next((row for row in rows if int(row.get("id", 0)) == int(text)), None)
            if hit:
                return hit
        return next(
            (row for row in rows if str(row.get("凭证编号", "")) == text or str(row.get("登记编号", "")) == text),
            None,
        )

    # ------------------------------------------------------------------
    # 签发
    # ------------------------------------------------------------------
    def issue_credential(
        self,
        template_id: int | str | None = None,
        facts: dict[str, Any] | None = None,
        *,
        template_no: str | None = None,
        issued_by: str = "业务人员",
        remark: str = "",
    ) -> dict[str, Any]:
        """按检索事实为指定模板签发适用凭证；条件不满足时拒绝签发并返回排除依据。"""
        raw_facts = dict(facts or {})

        template = self._find_template(template_id, template_no)
        if template is None:
            return self._result(False, "CREDENTIAL_TEMPLATE_NOT_FOUND", f"模板不存在：{template_id or template_no}")
        if template.get("status") != "已确认" or template.get("abnormal"):
            return self._result(
                False, "CREDENTIAL_TEMPLATE_INACTIVE",
                f"模板「{template.get('模板名称')}」当前不是已启用状态，不能签发适用凭证。",
            )

        evaluation = evaluate_template(template, raw_facts)
        if not evaluation["eligible"]:
            return {
                "ok": False,
                "code": "CONDITIONS_NOT_MET",
                "message": "模板办理条件校验未通过，不能签发适用凭证：" + "；".join(evaluation["exclusion_reasons"]),
                "evaluation": evaluation,
                "reasons": evaluation["exclusion_reasons"],
                "credential": None,
            }

        facts_norm = evaluation["facts"]
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            cred_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            cred_no = f"CRED-{cred_id:04d}"
            rule_snapshot = copy.deepcopy(evaluation["rules"])
            amount = facts_norm.get("amount")
            credential = {
                "id": cred_id,
                "status": "有效",
                "pending": False,
                "abnormal": False,
                "凭证编号": cred_no,
                "登记编号": cred_no,
                "模板ID": template.get("id"),
                "模板名称": template.get("模板名称", ""),
                "模板版本": template.get("版本号") or template.get("生效版本") or "",
                "合同类型": facts_norm.get("contract_type") or template.get("合同类型", ""),
                "业务地区": facts_norm.get("region") or "",
                "合同金额": amount if amount is not None else (facts_norm.get("amount_text") or ""),
                "签约方": facts_norm.get("party") or "",
                "状态": "有效",
                "签发人": issued_by,
                "签发时间": now_text(),
                "关联合同": "",
                "关联合同ID": None,
                "关联合同编号": "",
                "消费时间": "",
                "负责人": issued_by,
                "生效版本": template.get("版本号") or template.get("生效版本") or "",
                "备注说明": remark or (
                    f"按「{facts_norm.get('region') or '未指定地区'} / "
                    f"{format_amount(amount) if amount is not None else facts_norm.get('amount_text') or '未指定金额'}元」"
                    f"条件检索选中「{template.get('模板名称')}」后签发，绑定版本 {template.get('版本号')}"
                ),
                "检索事实": facts_norm,
                "适用原因": evaluation["reasons"],
                "排除依据": evaluation["exclusion_reasons"],
                "适用规则": rule_snapshot,
                "条件签名": condition_signature(evaluation["spec"]),
                "评估摘要": {
                    "eligible": True,
                    "fully_verified": evaluation["fully_verified"],
                    "reasons": evaluation["reasons"],
                    "evaluated_at": now_text(),
                },
                "提交记录": [],
            }
            rows.append(credential)

        return {
            "ok": True,
            "code": "CREDENTIAL_ISSUED",
            "message": f"已签发模板适用凭证 {cred_no}，绑定模板「{credential['模板名称']}」版本 {credential['模板版本']}。",
            "credential": credential,
            "evaluation": evaluation,
            "reasons": evaluation["reasons"],
        }

    @staticmethod
    def _find_template(template_id: Any, template_no: Any) -> dict[str, Any] | None:
        if template_id is not None and str(template_id).isdigit():
            hit = store.find("template", int(template_id))
            if hit:
                return hit
        rows = store.rows("template")
        for row in rows:
            if template_id is not None and str(row.get("id")) == str(template_id):
                return row
        if template_no:
            text = str(template_no)
            for row in rows:
                if str(row.get("登记编号", "")) == text or str(row.get("模板名称", "")) == text:
                    return row
        return None

    # ------------------------------------------------------------------
    # 校验（只读）
    # ------------------------------------------------------------------
    def assess(self, credential: dict[str, Any], values: dict[str, Any] | None = None,
               *, strict_current: bool = False) -> dict[str, Any]:
        """评估凭证当前能否用于一次创建请求；不写任何数据。"""
        values = values or {}
        sub_facts = self._submission_facts(credential, values)

        # 1) 凭证生命周期
        state = str(credential.get("状态") or credential.get("status") or "有效")
        if state == "已消费" or credential.get("关联合同ID"):
            return {
                "usable": False, "code": "CREDENTIAL_CONSUMED",
                "message": f"凭证 {credential.get('凭证编号')} 已消费并关联合同草稿 "
                           f"{credential.get('关联合同编号') or credential.get('关联合同') or credential.get('关联合同ID')}，"
                           "适用凭证一次性使用，不能再次创建草稿。",
                "reasons": ["凭证已被合同登记消费"], "drift": None,
                "snapshot_rules": [], "current_evaluation": None,
            }
        if state == "已失效":
            return {
                "usable": False, "code": "CREDENTIAL_REVOKED",
                "message": f"凭证 {credential.get('凭证编号')} 已失效：{credential.get('失效原因') or '凭证被作废或条件已不适用'}。",
                "reasons": [str(credential.get("失效原因") or "凭证已失效")], "drift": None,
                "snapshot_rules": [], "current_evaluation": None,
            }

        # 2) 签约方一致性：凭证签发给谁，就只能由谁使用
        cred_party = credential.get("签约方") or (credential.get("检索事实") or {}).get("party")
        submit_party = sub_facts.get("party")
        if cred_party and submit_party and str(cred_party).strip() != str(submit_party).strip():
            return {
                "usable": False, "code": "PARTY_MISMATCH",
                "message": f"签约方不一致：凭证 {credential.get('凭证编号')} 签发给「{cred_party}」，"
                           f"本次合同登记的签约主体为「{submit_party}」。仅可使用对所选签约方开放的模板资格，"
                           "不能借另一方留下的凭证生成合同草稿。",
                "reasons": [f"凭证签约方「{cred_party}」≠ 合同签约主体「{submit_party}」"],
                "drift": None, "snapshot_rules": [], "current_evaluation": None,
            }

        # 3) 用合同录入的实际事实复核凭证绑定版本的规则（读实际交易事实）
        snapshot_rules = credential.get("适用规则") or []
        snap_results = evaluate_snapshot_rules(snapshot_rules, sub_facts)
        snap_failed = [r for r in snap_results if r["passed"] is False]
        if snap_failed:
            return {
                "usable": False, "code": "CONDITION_MISMATCH",
                "message": "合同录入的实际业务条件不满足凭证所绑定模板版本的适用规则："
                           + "；".join(r["reason"] for r in snap_failed),
                "reasons": [r["reason"] for r in snap_failed],
                "drift": None, "snapshot_rules": snap_results, "current_evaluation": None,
            }

        # 4) 模板当前版本漂移
        template = self._find_template(credential.get("模板ID"), None)
        if template is None:
            return {
                "usable": False, "code": "TEMPLATE_GONE",
                "message": f"凭证绑定的模板 {credential.get('模板ID')} 已不存在，无法复核依据。",
                "reasons": ["模板已删除"], "drift": None,
                "snapshot_rules": snap_results, "current_evaluation": None,
            }
        current_eval = evaluate_template(template, sub_facts)
        drift_changes = diff_rule_sets(snapshot_rules, current_eval["rules"])
        version_changed = str(template.get("版本号") or "") != str(credential.get("模板版本") or "")
        signature_changed = condition_signature(current_eval["spec"]) != credential.get("条件签名")
        drift = None
        if drift_changes or version_changed or signature_changed:
            drift = {
                "bound_version": credential.get("模板版本"),
                "current_version": template.get("版本号") or template.get("生效版本"),
                "version_changed": version_changed,
                "changes": drift_changes,
                "current_eligible": current_eval["eligible"],
                "current_exclusion_reasons": current_eval["exclusion_reasons"],
                "message": self._drift_message(credential, template, drift_changes, current_eval),
            }

        # 严格策略：直接按模板当前条件校验（额度收紧后旧凭证不得再建草稿）
        if strict_current and not current_eval["eligible"]:
            return {
                "usable": False, "code": "CONDITION_MISMATCH_CURRENT",
                "message": "模板适用条件已按当前版本重新校验，实际交易事实不满足现行条件："
                           + "；".join(current_eval["exclusion_reasons"]),
                "reasons": current_eval["exclusion_reasons"],
                "drift": drift, "snapshot_rules": snap_results,
                "current_evaluation": current_eval,
            }

        return {
            "usable": True, "code": "READY", "message": "凭证校验通过",
            "reasons": [], "drift": drift,
            "snapshot_rules": snap_results, "current_evaluation": current_eval,
        }

    @staticmethod
    def _submission_facts(credential: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        """合同登记录入 -> 评估事实；地区缺省回落到凭证检索时固化的业务地区。"""
        facts = normalize_facts(values)
        saved = credential.get("检索事实") or {}
        if not facts.get("region") and saved.get("region"):
            facts["region"] = saved["region"]
            facts["region_canon"] = saved.get("region_canon")
        if not facts.get("contract_type") and credential.get("合同类型"):
            facts["contract_type"] = str(credential["合同类型"])
        # 金额以合同录入为准；未录入时才回落凭证事实。
        if facts.get("amount") is None and saved.get("amount") is not None:
            facts["amount"] = saved["amount"]
            facts["amount_text"] = saved.get("amount_text") or str(saved["amount"])
        if not facts.get("party") and credential.get("签约方"):
            facts["party"] = str(credential["签约方"])
        return facts

    @staticmethod
    def _drift_message(credential: dict[str, Any], template: dict[str, Any],
                        changes: list[dict[str, Any]], current_eval: dict[str, Any]) -> str:
        parts = [
            f"凭证 {credential.get('凭证编号')} 绑定的是模板「{template.get('模板名称')}」"
            f"评估版本 {credential.get('模板版本')}，模板当前版本为 {template.get('版本号')}，适用条件已变更"
        ]
        for change in changes:
            before = format_amount(change.get("before")) if change.get("field") == "amount" else change.get("before")
            after = format_amount(change.get("after")) if change.get("field") == "amount" else change.get("after")
            parts.append(f"「{change.get('label')}」由 {before} 调整为 {after}")
        if current_eval["exclusion_reasons"]:
            parts.append(
                "按当前条件复核本笔业务："
                + "；".join(str(reason).rstrip("。") for reason in current_eval["exclusion_reasons"])
            )
        else:
            parts.append("按当前条件复核本笔业务仍满足")
        return "；".join(parts) + "。"

    # ------------------------------------------------------------------
    # 消费：校验业务条件并创建合同草稿
    # ------------------------------------------------------------------
    def consume_credential(
        self,
        credential_ref: Any,
        values: dict[str, Any] | None = None,
        *,
        acknowledge_drift: bool = False,
        strict_current: bool = False,
    ) -> dict[str, Any]:
        """消费凭证：校验通过则创建合同草稿并把凭证置为已消费。

        返回统一结果字典：``ok`` 为是否已生成草稿；失败时带 ``code``、
        ``message``、``reasons`` 与原样 ``submitted`` 录入值，业务录入不丢失。
        """
        values = dict(values or {})
        credential = self.find_credential(credential_ref)
        if credential is None:
            return self._result(False, "CREDENTIAL_NOT_FOUND", f"模板适用凭证不存在：{credential_ref}", submitted=values)

        missing = [
            field for field in ("合同名称", "签约主体", "合同金额")
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            self._append_attempt(credential["id"], values, False, "MISSING_FIELDS",
                                 f"合同登记缺少必填字段：{'、'.join(missing)}")
            return self._result(False, "MISSING_FIELDS", f"合同登记缺少必填字段：{'、'.join(missing)}",
                                submitted=values)

        assessment = self.assess(credential, values, strict_current=strict_current)
        if not assessment["usable"]:
            self._append_attempt(credential["id"], values, False, assessment["code"], assessment["message"])
            return {
                "ok": False,
                "code": assessment["code"],
                "message": assessment["message"],
                "reasons": assessment["reasons"],
                "drift": assessment.get("drift"),
                "credential": credential,
                "draft": None,
                "submitted": values,
                "retryable": assessment["code"] in ("TEMPLATE_VERSION_DRIFT", "CONDITION_MISMATCH_CURRENT"),
            }

        drift = assessment.get("drift")
        if drift and not acknowledge_drift and not strict_current:
            message = drift["message"] + " 请核对调整内容；如该笔业务按凭证评估时的事实与版本继续办理，" \
                                         "确认漂移后重试，系统将按凭证绑定版本生成草稿并保留规则原文依据。"
            self._append_attempt(credential["id"], values, False, "TEMPLATE_VERSION_DRIFT", message)
            return {
                "ok": False,
                "code": "TEMPLATE_VERSION_DRIFT",
                "message": message,
                "reasons": [
                    f"{change.get('label', '')}：{change.get('change', '条件已调整')} "
                    f"{change.get('before')} -> {change.get('after')}"
                    for change in (drift.get("changes") or [])
                ],
                "drift": drift,
                "current_evaluation": assessment.get("current_evaluation"),
                "credential": credential,
                "draft": None,
                "submitted": values,
                "retryable": True,
                "needs_acknowledgement": True,
            }

        # 校验通过：创建合同草稿（延迟导入避免服务注册表循环依赖）
        from app.services.contract import ContractService

        basis = {
            "凭证编号": credential.get("凭证编号"),
            "凭证ID": credential.get("id"),
            "模板ID": credential.get("模板ID"),
            "模板名称": credential.get("模板名称"),
            "绑定模板版本": credential.get("模板版本"),
            "评估时间": credential.get("签发时间"),
            "交易事实": credential.get("检索事实"),
            "提交事实": self._submission_facts(credential, values),
            "适用规则": credential.get("适用规则") or [],
            "适用原因": credential.get("适用原因") or [],
            "漂移确认": (
                {"acknowledged": True, "drift": drift, "at": now_text()}
                if drift and acknowledge_drift else None
            ),
            "校验策略": "revalidate_current" if strict_current else "bind_evaluated",
        }
        draft = ContractService().create_applicability_draft(values, basis)
        if draft is None:
            return self._result(False, "DRAFT_CREATE_FAILED", "合同草稿创建失败，请检查录入字段。", submitted=values)

        updated = self._mark_consumed(credential["id"], draft, values, drift, acknowledge_drift)
        return {
            "ok": True,
            "code": "DRAFT_CREATED",
            "message": f"已凭凭证 {credential.get('凭证编号')} 创建合同草稿「{draft.get('合同名称')}」，"
                       f"绑定模板版本 {draft.get('模板版本')}，适用规则原文已随草稿留存。",
            "credential": updated,
            "draft": draft,
            "basis": basis,
            "drift": drift,
            "reasons": credential.get("适用原因") or [],
            "submitted": values,
        }

    # ------------------------------------------------------------------
    # 持久化辅助
    # ------------------------------------------------------------------
    def _append_attempt(self, credential_id: int, values: dict[str, Any],
                        ok: bool, code: str, message: str) -> None:
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            target = next((row for row in rows if int(row.get("id", 0)) == int(credential_id)), None)
            if target is None:
                return
            attempts = target.setdefault("提交记录", [])
            attempts.append({
                "seq": len(attempts) + 1,
                "time": now_text(),
                "ok": ok,
                "code": code,
                "message": message,
                "values": copy.deepcopy(values),
            })

    def _mark_consumed(self, credential_id: int, draft: dict[str, Any],
                       values: dict[str, Any], drift: dict[str, Any] | None,
                       acknowledged: bool) -> dict[str, Any]:
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            target = next((row for row in rows if int(row.get("id", 0)) == int(credential_id)), None)
            if target is None:
                return {}
            target["状态"] = "已消费"
            target["status"] = "已消费"
            target["pending"] = False
            target["关联合同ID"] = draft.get("id")
            target["关联合同编号"] = draft.get("登记编号", "")
            target["关联合同"] = f"{draft.get('登记编号', '')} {draft.get('合同名称', '')}".strip()
            target["消费时间"] = now_text()
            attempts = target.setdefault("提交记录", [])
            attempts.append({
                "seq": len(attempts) + 1,
                "time": now_text(),
                "ok": True,
                "code": "DRAFT_CREATED",
                "message": f"创建合同草稿 {draft.get('登记编号')}（id={draft.get('id')}）",
                "values": copy.deepcopy(values),
                "draft_id": draft.get("id"),
                "drift_acknowledged": bool(drift and acknowledged),
            })
            return copy.deepcopy(target)

    @staticmethod
    def _result(ok: bool, code: str, message: str, *, submitted: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "ok": ok, "code": code, "message": message,
            "credential": None, "draft": None, "reasons": [],
            "drift": None, "submitted": submitted or {},
        }

    # 领域语言别名：不同调用方可能使用“签发/生成凭证”“凭凭证建草稿”等命名。
    create_credential = issue_credential
    generate_credential = issue_credential
    apply_credential = consume_credential
    create_draft_from_credential = consume_credential
    create_contract_draft = consume_credential
    consume = consume_credential


# 类名别名，兼容不同调用方对该领域服务的命名习惯。
TemplateApplicabilityService = TemplateCredentialService
ApplicabilityService = TemplateCredentialService
CredentialService = TemplateCredentialService
