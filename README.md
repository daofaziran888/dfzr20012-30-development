# 合同风险条款审查台

法务、业务人员和签约方在审查台中对合同条款进行文本比对、风险提示和条款修正，系统基于本地规则匹配识别常见条款陷阱并提供替换建议。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/ApplicabilityView.vue   模板适用检索与凭证场景工作台
│   ├── src/data/modules.ts              业务模块配置
│   ├── src/api/              统一请求封装（含 applicability.ts）
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/template_flow.py  条件检索/凭证签发消费/依据复核接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/template_conditions.py   办理条件评估引擎（地区/额度/签约方）
│   ├── app/services/template_credential.py 模板适用凭证签发与消费
│   ├── app/services/template_version.py    模板条件版本留痕
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          SQLite 持久化仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 合同登记 | `contract` | 合同 | 合同名称、签约主体、合同金额 |
| 条款扫描 | `clause_scanner` | 扫描报告 | 被扫合同、扫描范围、扫描结果 |
| 风险记录 | `risk_entry` | 风险条目 | 风险类型、涉及条款、严重程度 |
| 修正建议 | `replacement` | 建议条目 | 原文摘录、风险说明、修正方案 |
| 审查规则 | `rule_set` | 规则 | 规则名称、适用情形、触发条件 |
| 模板管理 | `template` | 模板 | 模板名称、合同类型、版本号、适用地区、采购上限 |
| 适用凭证 | `template_credential` | 模板适用凭证 | 凭证编号、绑定模板版本、交易事实、适用规则原文、提交记录 |
| 版本留痕 | `template_version` | 模板版本记录 | 原版本号、新版本号、变更字段、变更前后原文 |
| 版本比对 | `compare` | 比对记录 | 基准版本、对比版本、差异数量 |
| 审批流程 | `approval` | 审批节点 | 审批人、审批意见、审批时间 |
| 签章管理 | `stamp` | 签章记录 | 签章类型、用章时间、用章人员 |
| 签约方信息 | `party_info` | 签约方 | 主体名称、统一代码、法定代表人 |
| 归档记录 | `archive` | 归档 | 归档分类、保存位置、保管期限 |
| 到期提醒 | `expiry` | 提醒记录 | 关联合同、到期性质、提醒日期 |
| 条款冲突 | `conflict` | 冲突记录 | 冲突条款、冲突根源、协商方案 |
| 补充协议 | `amendment` | 补充协议 | 原始合同、补充内容、签署日期 |
| 争议案件 | `dispute` | 案件 | 案由、涉案合同、标的金额 |
| 风险统计 | `statistics` | 统计报告 | 统计周期、合同总数、风险合同数 |
| 外聘意见 | `external_opinion` | 意见书 | 律所名称、出具日期、法律意见 |
| 案例库 | `knowledge` | 案例 | 案例名称、案由分类、裁判结果 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 模板适用凭证：按办理条件检索并凭凭证创建草稿

模板管理除“已启用 + 合同类型”外，新增按**实际交易事实**（合同类型、业务地区、
合同金额、所选签约方）评估办理条件的能力，并引入独立的「模板适用凭证」台账
（模块 key：`template_credential`）与「模板版本留痕」（`template_version`）。

领域规则：

1. **条件检索不伪装可用**：`TemplateService.search_applicable(facts)` 评估同类已启用
   模板的每条适用规则，返回 `candidates`（含 `eligible`、`reasons`、
   `exclusion_reasons`、规则原文 `source_text`）与 `usable`。地区/额度不匹配的模板
   留在结果中但 `eligible=false`，并给出可追溯的排除依据。金额支持 `80万`、
   `600,000` 等写法，地区支持省/市到大区（华北/华东…）的归并。
2. **凭证绑定实际评估版本**：选中可用模板签发凭证时，快照模板版本号、条件规则
   （含原文）与交易事实；条件不满足拒绝签发（`CONDITIONS_NOT_MET`）。
3. **登记消费凭证并生成草稿**：`TemplateCredentialService.consume_credential(ref, values)`
   用合同录入的实际金额/地区/签约方复核凭证绑定版本的规则，校验签约方一致
   （`PARTY_MISMATCH`：不能借另一方留下的凭证），通过后由
   `ContractService.create_applicability_draft` 创建**草稿**，草稿携带
   `适用依据`（规则原文快照、事实、凭证号、绑定版本）。凭证一次性消费，
   重复使用返回 `CREDENTIAL_CONSUMED`；每次请求的录入都记入凭证 `提交记录`。
4. **模板变更可复核**：负责人更新条件（如采购上限 100 万 → 60 万）时模板版本
   递增（v1.0 → v1.1），新旧值与新旧规则原文写入 `template_version`。旧凭证首次
   消费返回 `TEMPLATE_VERSION_DRIFT`（不建草稿、原样带回录入）；业务确认后带
   `acknowledge_drift=true` 重试，仍按凭证绑定的 v1.0 评估依据生成草稿。
   也可用 `strict_current=true` 要求按模板当前条件复核（额度收紧后旧凭证直接拒绝）。
5. **打开草稿定位原文**：`GET /api/contract/{id}/basis` 返回草稿绑定版本的规则
   原文与模板版本历史；`GET /api/template/{id}/evidence` 返回模板当前规则与变更历史。

主要接口（均有兼容别名，见 `app/routers/template_flow.py`）：

| 方法与路径 | 说明 |
| --- | --- |
| `GET/POST /api/template/applicable` | 按条件检索评估（别名 `/api/applicability/search`、`/api/template/search-applicable`） |
| `POST /api/template/{id}/conditions` | 负责人更新条件（`changes: {"采购上限": 600000}`），版本递增留痕 |
| `GET /api/template/{id}/evidence` | 模板当前规则原文 + 版本历史 |
| `POST /api/template_credential/issue` | 签发凭证（别名 `/api/template-credential/issue`、`/api/applicability/credentials/issue`） |
| `GET /api/template_credential/{ref}` | 凭证详情与提交记录 |
| `POST /api/template_credential/{ref}/consume` | 消费凭证建草稿（`acknowledge_drift` / `strict_current`；别名 `.../create-draft`、`/api/applicability/credentials/{ref}/consume`） |
| `GET /api/contract/{id}/basis` | 草稿适用规则原文与版本依据 |

种子场景（`app/seed.py`，可直接在前端「适用检索」页 `http://127.0.0.1:5173/applicability`
走查）：采购类两份模板——`id=4`「华东区域采购专用模板」仅适用华东（A 模板），
`id=2`「华北采购框架协议模板」适用华北、采购上限 1,000,000 元、对
「华北采购供应链有限公司」开放（B 模板，v1.0）。按华北 80 万检索仅 B 可用；
把 B 上限改成 60 万后，旧凭证首次创建触发漂移提示，确认重试生成绑定 v1.0 的
草稿且录入完整；同金额 80 万再次检索时 B 因 `800000 > 600000` 被排除、
A 仍因地区排除，旧凭证已消费不可再用。

验收测试：`backend/tests/test_template_applicability.py`（8 个用例覆盖检索排除、
凭证版本绑定、额度调整漂移重试、录入留存、凭证一次性、跨签约方隔离、严格策略与
旧链路回归）；运行 `cd backend && .venv/bin/python -m pytest tests/ -q`。
