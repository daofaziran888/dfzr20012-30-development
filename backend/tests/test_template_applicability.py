"""模板适用凭证场景验收测试。

完整复现任务场景：
1. 按「华北 / 80万 / 采购」检索，两份同类模板 A（华东指定地区）与 B（华北，
   采购上限 100 万），A 因地区不匹配被排除并给出依据，B 可用并签发凭证；
2. 负责人把 B 的采购上限改成 60 万，版本 v1.0 -> v1.1，旧规则原文入版本历史；
3. 业务仍用原凭证发起创建：首次返回版本漂移与调整依据且录入原样带回；
   核对调整后重试（确认漂移）生成绑定 v1.0 的合同草稿，录入无丢失、
   规则原文可定位；旧凭证随即被消费，不能再次使用；
4. 同金额 80 万再次检索：B 因额度 800000 > 600000 被排除，A 仍因地区排除，
   无法再为 B 签发凭证；
5. 签约方隔离：不能借另一方留下的凭证生成草稿；
6. 严格策略下旧凭证按当前条件复核直接拒绝。
"""
from __future__ import annotations

import os

import pytest

os.environ["WORKBENCH_DB"] = "runtime/test_workbench.sqlite3"

pytestmark = pytest.mark.usefixtures("clean_db")

REGION = "华北"
AMOUNT_SEARCH = "80万"
AMOUNT = 800000
NEW_CAP = 600000
PARTY = "华北采购供应链有限公司"
A_TEMPLATE_ID = 4  # 华东区域采购专用模板（只用于指定地区）
B_TEMPLATE_ID = 2  # 华北采购框架协议模板（场景中选中的 B）


def _search_facts(**overrides):
    facts = {"contract_type": "采购", "region": REGION, "amount": AMOUNT_SEARCH, "party": PARTY}
    facts.update(overrides)
    return facts


def _business_values(**overrides):
    values = {
        "合同名称": "华北区域80万采购业务合同",
        "签约主体": PARTY,
        "合同金额": AMOUNT,
        "签署日期": "2026-12-02",
        "业务地区": REGION,
        "备注说明": "业务已填写的合同录入内容，重试后不得丢失",
    }
    values.update(overrides)
    return values


# ============================================================
# 1. 条件检索：A 地区排除、B 可用，且都带可追溯依据
# ============================================================
def test_search_by_conditions_separates_usable_and_excluded():
    from app.services.template import TemplateService

    report = TemplateService().search_applicable(_search_facts())
    candidates = {c["template_id"]: c for c in report["candidates"]}

    # 同一笔采购业务恰好找到两份同类（已启用采购）模板
    assert set(candidates) == {A_TEMPLATE_ID, B_TEMPLATE_ID}, report["candidates"]

    b = candidates[B_TEMPLATE_ID]
    a = candidates[A_TEMPLATE_ID]

    assert b["eligible"] is True
    assert b["version"] == "v1.0"
    assert report["usable_count"] == 1
    assert [c["template_id"] for c in report["usable"]] == [B_TEMPLATE_ID]

    # B 的地区与额度规则都读了实际事实并通过
    codes = {r["code"]: r for r in b["rules"]}
    assert codes["TPL-B-REGION"]["passed"] is True
    assert codes["TPL-B-CAP"]["passed"] is True
    assert codes["TPL-B-CAP"]["actual"] == AMOUNT
    assert "1,000,000" in codes["TPL-B-CAP"]["source_text"]
    assert any("华北" in reason for reason in b["reasons"])

    # A 不得伪装成可用：地区硬规则不通过，排除依据写明实际地区与指定地区
    assert a["eligible"] is False
    assert a["failed_rules"][0]["code"] == "TPL-A-REGION"
    reason = a["exclusion_reasons"][0]
    assert "华北" in reason and "华东" in reason
    assert "地区不匹配" in reason
    # A 的额度其实满足（上限 300 万），不影响地区排除结论
    cap_rule = next(r for r in a["rules"] if r["code"] == "TPL-A-CAP")
    assert cap_rule["passed"] is True


def test_amount_string_and_region_aliases_are_parsed():
    from app.services.template_conditions import parse_amount, canonical_region

    assert parse_amount("80万") == 800000.0
    assert parse_amount("60万元") == 600000.0
    assert parse_amount("1,000,000") == 1_000_000.0
    assert parse_amount(800000) == 800000.0
    assert canonical_region("北京市") == "华北"
    assert canonical_region("上海") == "华东"
    assert canonical_region("华北地区") == "华北"


# ============================================================
# 2. 选中 B 签发凭证：绑定实际评估版本与规则原文快照
# ============================================================
def test_issue_credential_binds_evaluated_version():
    from app.services.template import TemplateService
    from app.services.template_credential import TemplateCredentialService
    from app.store import store

    issue = TemplateCredentialService().issue_credential(
        template_id=B_TEMPLATE_ID, facts=_search_facts(), issued_by="业务小林")
    assert issue["ok"] is True, issue["message"]
    cred = issue["credential"]

    assert cred["凭证编号"] == "CRED-0001"
    assert cred["状态"] == "有效"
    assert cred["模板ID"] == B_TEMPLATE_ID
    assert cred["模板版本"] == "v1.0"
    assert cred["业务地区"] == "华北"
    assert cred["合同金额"] == AMOUNT
    assert cred["签约方"] == PARTY
    cap_snapshot = next(r for r in cred["适用规则"] if r["code"] == "TPL-B-CAP")
    assert cap_snapshot["value"] == 1_000_000
    assert "1,000,000" in cap_snapshot["source_text"]
    assert cred["检索事实"]["amount"] == AMOUNT

    # 凭证已作为独立模块持久化，可在凭证台账中查到
    rows = store.rows("template_credential")
    assert len(rows) == 1 and rows[0]["凭证编号"] == "CRED-0001"


# ============================================================
# 3-6. 核心场景：额度调整 -> 旧凭证首次被漂移拦截 -> 重试生成草稿 ->
#       凭证消费 -> 同金额新检索 B 被排除 -> 依据可复核
# ============================================================
def test_full_drift_retry_and_research_scenario():
    from app.services.contract import ContractService
    from app.services.template import TemplateService
    from app.services.template_credential import TemplateCredentialService

    template_svc = TemplateService()
    cred_svc = TemplateCredentialService()
    contract_svc = ContractService()

    # 搜索并选 B，签发原凭证
    issue = cred_svc.issue_credential(template_id=B_TEMPLATE_ID, facts=_search_facts())
    assert issue["ok"] is True
    cred_id = issue["credential"]["id"]

    # 负责人把额度改成 60 万
    update = template_svc.update_purchase_cap(
        B_TEMPLATE_ID, NEW_CAP, actor="李法务（模板负责人）", reason="年度采购上限收紧")
    assert update["ok"] is True, update["message"]
    assert update["old_version"] == "v1.0"
    assert update["new_version"] == "v1.1"

    template_now = template_svc.get_entry(B_TEMPLATE_ID)
    assert template_now["采购上限"] == NEW_CAP
    assert template_now["版本号"] == "v1.1"

    history = template_svc.get_version_history(B_TEMPLATE_ID)
    assert len(history) == 1
    h = history[0]
    assert h["变更字段"] == "采购上限"
    assert h["变更前"] == 1_000_000
    assert h["变更后"] == NEW_CAP
    # 旧版本规则原文完整保留，可复核评估依据
    assert "1,000,000" in h["变更前原文"] and "壹佰万元整" in h["变更前原文"]
    assert "600,000" in h["变更后原文"] and "陆拾万元整" in h["变更后原文"]

    # 原凭证快照不受模板变更影响，仍绑定 v1.0 / 100 万规则
    cred = cred_svc.find_credential(cred_id)
    assert cred["模板版本"] == "v1.0"
    old_cap_rule = next(r for r in cred["适用规则"] if r["code"] == "TPL-B-CAP")
    assert old_cap_rule["value"] == 1_000_000

    values = _business_values()

    # 业务仍拿原凭证发起创建（第一次）：发现调整，系统不建草稿并带回录入
    first = cred_svc.consume_credential(cred_id, values)
    assert first["ok"] is False
    assert first["code"] == "TEMPLATE_VERSION_DRIFT"
    assert first["needs_acknowledgement"] is True
    assert "600,000" in first["message"] or "60万" in first["message"]
    assert "1,000,000" in first["message"]
    # 调整后按当前条件复核 80 万已不满足
    assert first["drift"]["current_eligible"] is False
    assert any("600,000" in r or "60万" in r for r in first["drift"]["current_exclusion_reasons"])
    # 业务录入原样返回，没有丢失
    assert first["submitted"]["合同名称"] == values["合同名称"]
    assert first["submitted"]["签约主体"] == PARTY
    assert first["submitted"]["合同金额"] == AMOUNT

    # 第一次失败没有产生合同草稿，凭证仍为有效（等待业务确认重试）
    assert contract_svc.list_entries(page=1, size=200)[1] == 3  # 仅种子合同 3 条
    assert cred_svc.find_credential(cred_id)["状态"] == "有效"

    # 业务核对调整后重试原创建（确认漂移，按凭证绑定的 v1.0 评估依据）
    retry = cred_svc.consume_credential(cred_id, values, acknowledge_drift=True)
    assert retry["ok"] is True, retry["message"]
    draft = retry["draft"]
    assert draft["status"] == "草稿"  # 合同登记生成的是草稿，不是直接已确认
    assert draft["合同名称"] == values["合同名称"]          # 录入无丢失
    assert draft["签约主体"] == PARTY
    assert draft["合同金额"] == AMOUNT
    assert draft["业务地区"] == "华北"
    assert draft["备注说明"] == values["备注说明"]
    assert draft["凭证编号"] == "CRED-0001"
    assert draft["模板ID"] == B_TEMPLATE_ID
    assert draft["模板版本"] == "v1.0"                     # 绑定实际评估的模板版本
    assert "1,000,000" in draft["适用规则原文"]            # 草稿内可定位旧版规则原文

    # 凭证已消费，旧凭证不能继续用于生成第二份草稿
    consumed = cred_svc.find_credential(cred_id)
    assert consumed["状态"] == "已消费"
    assert consumed["关联合同ID"] == draft["id"]
    again = cred_svc.consume_credential(cred_id, values, acknowledge_drift=True)
    assert again["ok"] is False and again["code"] == "CREDENTIAL_CONSUMED"

    # 凭证上留存了两次失败尝试 + 一次成功尝试的完整录入
    attempts = consumed["提交记录"]
    codes = [a["code"] for a in attempts]
    assert "TEMPLATE_VERSION_DRIFT" in codes and "DRAFT_CREATED" in codes
    drift_attempt = next(a for a in attempts if a["code"] == "TEMPLATE_VERSION_DRIFT")
    assert drift_attempt["values"]["合同名称"] == values["合同名称"]

    # 打开草稿能定位适用规则原文与模板版本历史
    basis = contract_svc.get_applicability_basis(draft["id"])
    assert basis is not None
    assert basis["bound_version"] == "v1.0"
    rule_texts = basis["rule_texts"]
    assert "TPL-B-REGION" in str(basis["basis"]["适用规则"])
    assert "第1条 适用范围" in rule_texts and "第2条 采购上限" in rule_texts
    assert len(basis["template_evidence"]["version_history"]) == 1
    assert basis["template_evidence"]["current_version"] == "v1.1"

    # 之后再检索金额相同（80 万）的新申请：B 现行上限 60 万 -> 额度排除；
    # A 仍因指定华东地区排除；没有任何可用模板
    report = template_svc.search_applicable(_search_facts())
    after = {c["template_id"]: c for c in report["candidates"]}
    assert report["usable_count"] == 0
    assert after[B_TEMPLATE_ID]["eligible"] is False
    b_reason = after[B_TEMPLATE_ID]["exclusion_reasons"][0]
    assert "额度不匹配" in b_reason and "800,000" in b_reason and "600,000" in b_reason
    assert after[A_TEMPLATE_ID]["eligible"] is False
    assert "地区不匹配" in after[A_TEMPLATE_ID]["exclusion_reasons"][0]

    # 旧凭证核对：已消费不可再用；且按当前事实校验也不再满足现行条件
    check = cred_svc.assess(consumed, values)
    assert check["usable"] is False and check["code"] == "CREDENTIAL_CONSUMED"

    # 对已被排除的 B 重新签发凭证必须被拒绝（不能把不匹配模板伪装成可用）
    reissue = cred_svc.issue_credential(template_id=B_TEMPLATE_ID, facts=_search_facts())
    assert reissue["ok"] is False
    assert reissue["code"] == "CONDITIONS_NOT_MET"


# ============================================================
# 4. 签约方隔离：不能借另一方留下的凭证生成草稿
# ============================================================
def test_cannot_use_another_party_credential():
    from app.services.template_credential import TemplateCredentialService

    cred_svc = TemplateCredentialService()

    # 上海贸易在华东用 A 模板留有一份凭证
    issue_a = cred_svc.issue_credential(
        template_id=A_TEMPLATE_ID,
        facts={"contract_type": "采购", "region": "华东", "amount": 500000,
               "party": "上海贸易有限公司"},
        issued_by="业务-上海",
    )
    assert issue_a["ok"] is True, issue_a["message"]
    other_cred_id = issue_a["credential"]["id"]

    # 华北业务方拿这份（另一方留下的）凭证，把签约主体改成自己
    result = cred_svc.consume_credential(other_cred_id, {
        "合同名称": "借用凭证测试合同",
        "签约主体": PARTY,
        "合同金额": 500000,
        "业务地区": "华北",
    })
    assert result["ok"] is False
    assert result["code"] == "PARTY_MISMATCH"
    assert "不能借另一方留下的凭证" in result["message"]
    assert result["draft"] is None

    # 反向：B 凭证签发给华北采购供应链，也不能给上海贸易使用
    issue_b = cred_svc.issue_credential(template_id=B_TEMPLATE_ID, facts=_search_facts(amount=500000))
    assert issue_b["ok"] is True
    result2 = cred_svc.consume_credential(issue_b["credential"]["id"], {
        "合同名称": "反向借用测试",
        "签约主体": "上海贸易有限公司",
        "合同金额": 500000,
    })
    assert result2["ok"] is False
    assert result2["code"] == "PARTY_MISMATCH"


# ============================================================
# 5. 严格策略：额度收紧后，旧凭证按模板当前条件复核直接拒绝
# ============================================================
def test_strict_current_policy_rejects_stale_credential():
    from app.services.template import TemplateService
    from app.services.template_credential import TemplateCredentialService
    from app.store import store

    template_svc = TemplateService()
    cred_svc = TemplateCredentialService()

    issue = cred_svc.issue_credential(template_id=B_TEMPLATE_ID, facts=_search_facts())
    cred_id = issue["credential"]["id"]
    template_svc.update_purchase_cap(B_TEMPLATE_ID, NEW_CAP, actor="李法务")

    before_contracts = len(store.rows("contract"))
    result = cred_svc.consume_credential(
        cred_id, _business_values(), strict_current=True)
    assert result["ok"] is False
    assert result["code"] == "CONDITION_MISMATCH_CURRENT"
    assert any("600,000" in r for r in result["reasons"])
    assert len(store.rows("contract")) == before_contracts  # 未生成草稿
    # 凭证未被消费，仍可走默认漂移确认路径
    assert cred_svc.find_credential(cred_id)["状态"] == "有效"


# ============================================================
# 6.  happy path：无变更时凭证直接创建草稿，且通用模板旧链路不受影响
# ============================================================
def test_credential_happy_path_creates_draft_directly():
    from app.services.contract import ContractService
    from app.services.template_credential import TemplateCredentialService

    cred_svc = TemplateCredentialService()
    issue = cred_svc.issue_credential(template_id=B_TEMPLATE_ID, facts=_search_facts(amount=600000))
    assert issue["ok"] is True
    result = cred_svc.consume_credential(issue["credential"]["id"], _business_values(
        合同名称="额度内采购合同", 合同金额=600000))
    assert result["ok"] is True, result["message"]
    draft = result["draft"]
    assert draft["status"] == "草稿"
    assert draft["模板版本"] == "v1.0"
    assert draft["凭证编号"] == "CRED-0001"
    assert ContractService().get_entry(draft["id"]) is not None


def test_legacy_template_to_contract_still_confirmed():
    """旧链路 TemplateService.create_contract_from_template 行为保持不变。"""
    from app.services.template import TemplateService

    svc = TemplateService()
    active = svc.get_active_templates()
    assert len(active) >= 1
    contract = svc.create_contract_from_template(active[0]["id"], "旧链路模板合同", "旧链路公司", 200000)
    assert contract is not None
    assert contract["status"] == "已确认"
