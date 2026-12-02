"""模板适用流程接口：条件检索、凭证签发与消费、条件变更、依据原文定位。

路由在通用资源路由之前注册，显式路径优先于 ``/api/{module}/{entry_id}``
这类动态匹配，避免 ``applicable``、``consume`` 等段被当成记录 id。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.services.contract import ContractService
from app.services.template import TemplateService
from app.services.template_credential import TemplateCredentialService

router = APIRouter(prefix="/api", tags=["模板适用流程"])

template_svc = TemplateService()
credential_svc = TemplateCredentialService()
contract_svc = ContractService()


class SearchPayload(BaseModel):
    contract_type: str | None = None
    region: str | None = None
    amount: Any = None
    party: str | None = None
    keyword: str | None = None
    facts: dict[str, Any] = Field(default_factory=dict)


class IssuePayload(BaseModel):
    template_id: int | str | None = None
    template_no: str | None = None
    facts: dict[str, Any] = Field(default_factory=dict)
    contract_type: str | None = None
    region: str | None = None
    amount: Any = None
    party: str | None = None
    issued_by: str = "业务人员"
    remark: str | None = None


class ConsumePayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    acknowledge_drift: bool = False
    strict_current: bool = False


class ConditionUpdatePayload(BaseModel):
    changes: dict[str, Any] = Field(default_factory=dict)
    采购上限: Any = None
    适用地区: Any = None
    开放签约方: Any = None
    actor: str = "模板负责人"
    reason: str | None = None


def _facts_from_query(
    contract_type: str | None, region: str | None, amount: str | None, party: str | None
) -> dict[str, Any]:
    return {
        "contract_type": contract_type,
        "region": region,
        "amount": amount,  # 引擎支持 “80万” / “800000” 等写法
        "party": party,
    }


@router.get("/template/applicable")
@router.get("/template/search-applicable")
@router.get("/applicability/search")
def search_applicable_get(
    contract_type: str | None = Query(default=None),
    region: str | None = Query(default=None),
    amount: str | None = Query(default=None),
    party: str | None = Query(default=None),
) -> dict[str, Any]:
    """按华北/80万这类实际交易事实检索可用模板，返回每份模板的适用原因/排除依据。"""
    facts = _facts_from_query(contract_type, region, amount, party)
    return template_svc.search_applicable(facts)


@router.post("/template/applicable")
@router.post("/template/search-applicable")
@router.post("/applicability/search")
def search_applicable_post(payload: SearchPayload) -> dict[str, Any]:
    facts = dict(payload.facts or {})
    for key, value in (
        ("contract_type", payload.contract_type),
        ("region", payload.region),
        ("amount", payload.amount),
        ("party", payload.party),
    ):
        if value is not None and value != "":
            facts[key] = value
    return template_svc.search_applicable(facts)


@router.post("/template/{template_id}/conditions")
def update_template_conditions(template_id: int, payload: ConditionUpdatePayload) -> dict[str, Any]:
    """负责人调整模板办理条件（如把采购上限改为 60 万），版本递增并留存原文历史。"""
    changes = dict(payload.changes or {})
    for key in ("采购上限", "适用地区", "开放签约方"):
        value = getattr(payload, key)
        if value is not None and value != "":
            changes[key] = value
    return template_svc.update_template_conditions(
        template_id, changes, actor=payload.actor, reason=payload.reason or ""
    )


@router.get("/template/{template_id}/evidence")
def template_evidence(template_id: int) -> dict[str, Any]:
    """定位模板当前适用规则原文与版本变更历史（复核依据）。"""
    evidence = template_svc.get_evidence(template_id)
    if evidence is None:
        return {"ok": False, "message": f"模板 {template_id} 不存在。"}
    return {"ok": True, **evidence}


@router.post("/template_credential/issue")
@router.post("/template-credential/issue")
@router.post("/applicability/credentials/issue")
def issue_credential(payload: IssuePayload) -> dict[str, Any]:
    """从检索结果中选中某份模板，签发绑定评估版本的模板适用凭证。"""
    facts = dict(payload.facts or {})
    for key, value in (
        ("contract_type", payload.contract_type),
        ("region", payload.region),
        ("amount", payload.amount),
        ("party", payload.party),
    ):
        if value is not None and value != "":
            facts[key] = value
    return credential_svc.issue_credential(
        template_id=payload.template_id,
        facts=facts,
        template_no=payload.template_no,
        issued_by=payload.issued_by,
        remark=payload.remark or "",
    )


@router.get("/template_credential/{cred_ref}")
def get_credential(cred_ref: str) -> dict[str, Any]:
    """查看凭证及其适用规则原文、历次创建请求的录入留存。"""
    credential = credential_svc.find_credential(cred_ref)
    if credential is None:
        return {"ok": False, "message": f"模板适用凭证不存在：{cred_ref}"}
    return {"ok": True, "credential": credential}


@router.post("/template_credential/{cred_ref}/consume")
@router.post("/template_credential/{cred_ref}/create-draft")
@router.post("/applicability/credentials/{cred_ref}/consume")
def consume_credential(cred_ref: str, payload: ConsumePayload) -> dict[str, Any]:
    """合同登记消费凭证：校验业务条件与签约方，通过后创建合同草稿。

    模板版本漂移且未确认时返回 ``TEMPLATE_VERSION_DRIFT``（不建草稿），
    业务核对调整后带 ``acknowledge_drift=true`` 重试原创建，即按凭证
    绑定的评估版本生成草稿。
    """
    return credential_svc.consume_credential(
        cred_ref,
        payload.values,
        acknowledge_drift=payload.acknowledge_drift,
        strict_current=payload.strict_current,
    )


@router.get("/contract/{contract_id}/basis")
def contract_basis(contract_id: int) -> dict[str, Any]:
    """打开合同草稿后定位其适用规则原文、绑定版本与模板变更历史。"""
    basis = contract_svc.get_applicability_basis(contract_id)
    if basis is None:
        return {"ok": False, "message": f"合同 {contract_id} 不存在。"}
    return {"ok": True, **basis}
