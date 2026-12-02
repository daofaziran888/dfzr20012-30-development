<template>
  <section class="page applicability-page" data-testid="applicability-view">
    <header class="page-head">
      <div>
        <h2>模板适用检索与凭证</h2>
        <p class="page-desc">
          按合同办理条件（合同类型、业务地区、合同金额、签约方）读取实际交易事实评估模板；
          不匹配的模板会标明排除依据，选中的模板签发绑定版本的适用凭证，合同登记凭凭证生成可复核依据的草稿。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn ghost" data-testid="scenario-reset" type="button" @click="resetScenario">
          重置为华北80万场景
        </button>
        <button class="btn" data-testid="refresh-credentials" type="button" @click="refreshCredentials">
          刷新凭证台账
        </button>
      </div>
    </header>

    <!-- 第一步：交易事实检索 -->
    <form class="filter-bar fact-form" data-testid="fact-search-form" @submit.prevent="runSearch">
      <label class="filter-item">
        <span>合同类型</span>
        <input v-model="facts.contract_type" data-testid="fact-contract_type" placeholder="如 采购" />
      </label>
      <label class="filter-item">
        <span>业务地区</span>
        <input v-model="facts.region" data-testid="fact-region" placeholder="如 华北" />
      </label>
      <label class="filter-item">
        <span>合同金额（元，可填 80万）</span>
        <input v-model="facts.amount" data-testid="fact-amount" placeholder="如 800000 或 80万" />
      </label>
      <label class="filter-item">
        <span>所选签约方</span>
        <input v-model="facts.party" data-testid="fact-party" placeholder="签约主体名称" />
      </label>
      <button class="btn primary" data-testid="search-applicable" type="submit" :disabled="searching">
        {{ searching ? '评估中…' : '检索可用模板' }}
      </button>
    </form>

    <p v-if="searchError" class="banner error" role="alert" data-testid="search-error">{{ searchError }}</p>
    <p v-if="report" class="banner info" data-testid="search-summary">{{ report.message }}</p>

    <!-- 第二步：候选模板评估结果（含适用原因 / 排除依据 / 规则原文） -->
    <div v-if="report" class="candidate-grid" data-testid="candidate-grid">
      <article
        v-for="candidate in report.candidates"
        :key="candidate.template_id"
        class="candidate-card"
        :class="candidate.eligible ? 'is-usable' : 'is-excluded'"
        :data-testid="`candidate-${candidate.template_id}`"
        :data-eligible="String(candidate.eligible)"
      >
        <header class="candidate-head">
          <div>
            <h3>
              {{ candidate.template_name }}
              <span class="version-tag">{{ candidate.version }}</span>
            </h3>
            <p class="candidate-meta">
              {{ candidate.registration_no }} · {{ candidate.contract_type }} · 负责人 {{ candidate.owner }}
              · 状态 {{ candidate.status }}
            </p>
          </div>
          <span class="badge" :class="candidate.eligible ? 'badge-ok' : 'badge-bad'"
                :data-testid="`candidate-badge-${candidate.template_id}`">
            {{ candidate.eligible ? '满足办理条件 · 可用' : '条件不匹配 · 排除' }}
          </span>
        </header>

        <ul class="rule-list">
          <li v-for="rule in candidate.rules" :key="rule.code" class="rule-item"
              :data-testid="`rule-${candidate.template_id}-${rule.code}`">
            <div class="rule-line">
              <span class="rule-state" :class="stateClass(rule.passed)">{{ stateText(rule.passed) }}</span>
              <strong>{{ rule.name }}</strong>
              <span class="rule-fact">
                实际：{{ displayActual(rule.actual) }} ｜ 条件：{{ displayExpected(rule) }}
              </span>
            </div>
            <p class="rule-reason" :class="rule.passed === false ? 'reason-bad' : 'reason-ok'">{{ rule.reason }}</p>
            <blockquote v-if="rule.source_text" class="rule-source" data-testid="rule-source">
              <span class="source-label">适用规则原文</span>{{ rule.source_text }}
            </blockquote>
          </li>
        </ul>

        <div v-if="candidate.eligible" class="candidate-actions">
          <button class="btn primary" :data-testid="`issue-${candidate.template_id}`" type="button"
                  :disabled="issuingId === candidate.template_id"
                  @click="issueCredentialFor(candidate.template_id)">
            {{ issuingId === candidate.template_id ? '签发中…' : `选择该模板并签发适用凭证` }}
          </button>
        </div>
        <div v-else class="exclusion-box" :data-testid="`exclusion-${candidate.template_id}`">
          <strong>排除依据：</strong>
          <ul>
            <li v-for="reason in candidate.exclusion_reasons" :key="reason">{{ reason }}</li>
          </ul>
        </div>
      </article>
    </div>

    <!-- 第三步：负责人调整额度（场景中的“负责人将额度改成 60 万”） -->
    <section class="quota-panel" data-testid="quota-panel">
      <h3>负责人调整模板办理条件</h3>
      <div class="quota-form">
        <label class="filter-item">
          <span>目标模板</span>
          <select v-model.number="quotaTemplateId" data-testid="quota-template">
            <option v-for="c in report?.candidates ?? []" :key="c.template_id" :value="c.template_id">
              {{ c.template_id }} · {{ c.template_name }}（{{ c.version }}）
            </option>
          </select>
        </label>
        <label class="filter-item">
          <span>新采购上限（元）</span>
          <input v-model="quotaValue" data-testid="quota-input" placeholder="如 600000" />
        </label>
        <label class="filter-item">
          <span>操作人</span>
          <input v-model="quotaActor" data-testid="quota-actor" />
        </label>
        <button class="btn" data-testid="update-quota" type="button" :disabled="updatingQuota" @click="updateQuota">
          {{ updatingQuota ? '更新中…' : '更新采购上限（版本递增留痕）' }}
        </button>
      </div>
      <p v-if="quotaMessage" class="banner" :class="quotaOk ? 'info' : 'error'" data-testid="quota-message">
        {{ quotaMessage }}
      </p>
    </section>

    <!-- 第四步：适用凭证台账与合同登记 -->
    <section class="credential-section">
      <div class="section-head">
        <h3>模板适用凭证台账</h3>
        <span class="muted">凭证绑定实际评估的模板版本；消费后生成合同草稿并一次性失效。</span>
      </div>
      <div class="table-scroll">
        <table class="data-table" data-testid="credential-table">
          <thead>
            <tr>
              <th>凭证编号</th><th>模板 / 绑定版本</th><th>交易事实</th><th>签约方</th>
              <th>状态</th><th>签发时间</th><th>关联草稿</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="cred in credentials" :key="cred.id" :data-testid="`cred-row-${cred.id}`">
              <td>{{ cred.凭证编号 }}</td>
              <td>{{ cred.模板名称 }}<br /><span class="version-tag">{{ cred.模板版本 }}</span></td>
              <td>{{ cred.业务地区 || '—' }} / {{ money(cred.合同金额) }} 元</td>
              <td>{{ cred.签约方 || '—' }}</td>
              <td>
                <span class="badge" :class="cred.状态 === '有效' ? 'badge-ok' : cred.状态 === '已消费' ? 'badge-info' : 'badge-bad'">
                  {{ cred.状态 }}
                </span>
              </td>
              <td>{{ cred.签发时间 }}</td>
              <td>{{ cred.关联合同 || '—' }}</td>
              <td class="row-actions">
                <button v-if="cred.状态 === '有效'" class="link" :data-testid="`open-draft-${cred.id}`"
                        type="button" @click="openDraft(cred)">登记合同草稿</button>
                <button class="link" :data-testid="`toggle-attempts-${cred.id}`" type="button"
                        @click="toggleAttempts(cred.id)">
                  {{ expandedCred === cred.id ? '收起录入记录' : '录入/校验记录' }}
                </button>
                <button v-if="cred.关联合同ID" class="link" :data-testid="`view-basis-${cred.id}`"
                        type="button" @click="openBasis(Number(cred.关联合同ID))">查看适用依据原文</button>
              </td>
            </tr>
            <tr v-if="!credentials.length">
              <td colspan="8" class="empty-state">暂无适用凭证：先在上方按条件检索并选择可用模板签发。</td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 凭证提交记录（业务录入留存核对） -->
      <div v-for="cred in credentials" :key="`attempts-${cred.id}`" v-show="expandedCred === cred.id"
           class="attempt-panel" :data-testid="`attempts-${cred.id}`">
        <h4>{{ cred.凭证编号 }} 的创建请求记录（核对业务录入是否丢失）</h4>
        <table class="data-table">
          <thead><tr><th>#</th><th>时间</th><th>结果</th><th>代码</th><th>说明</th><th>录入内容</th></tr></thead>
          <tbody>
            <tr v-for="attempt in cred.提交记录 ?? []" :key="attempt.seq">
              <td>{{ attempt.seq }}</td>
              <td>{{ attempt.time }}</td>
              <td><span class="badge" :class="attempt.ok ? 'badge-ok' : 'badge-bad'">{{ attempt.ok ? '成功' : '拦截' }}</span></td>
              <td>{{ attempt.code }}</td>
              <td class="attempt-msg">{{ attempt.message }}</td>
              <td class="attempt-values">{{ formatAttemptValues(attempt.values) }}</td>
            </tr>
            <tr v-if="!(cred.提交记录 ?? []).length">
              <td colspan="6" class="empty-state">尚无创建请求记录。</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 合同草稿登记弹窗：消费凭证 -->
    <div v-if="draftCred" class="modal-backdrop" data-testid="draft-modal">
      <form class="modal modal-wide" @submit.prevent="submitDraft(false)">
        <h3>凭 {{ draftCred.凭证编号 }} 登记合同草稿</h3>
        <p class="modal-context">
          模板：{{ draftCred.模板名称 }}（评估绑定版本 <strong>{{ draftCred.模板版本 }}</strong>）；
          事实：{{ draftCred.业务地区 }} / {{ money(draftCred.合同金额) }} 元 / {{ draftCred.签约方 }}
        </p>

        <div v-if="consumeResult?.ok && consumeResult.draft" class="success-panel" data-testid="draft-success">
          <strong>合同草稿已创建：</strong>{{ consumeResult.draft['登记编号'] }}
          「{{ consumeResult.draft['合同名称'] }}」，状态为草稿，绑定模板版本
          {{ consumeResult.draft['模板版本'] }}。
          <div class="page-actions">
            <button class="btn primary" data-testid="open-basis-from-draft" type="button"
                    @click="openBasis(Number(consumeResult.draft?.id))">打开草稿定位适用规则原文</button>
            <button class="btn" type="button" @click="closeDraft">关闭</button>
          </div>
        </div>

        <template v-else>
          <div class="draft-grid">
            <label class="create-field"><span>合同名称 *</span>
              <input v-model="draftValues['合同名称']" data-testid="draft-合同名称" required /></label>
            <label class="create-field"><span>签约主体 *（须与凭证一致）</span>
              <input v-model="draftValues['签约主体']" data-testid="draft-签约主体" required /></label>
            <label class="create-field"><span>合同金额（元）*</span>
              <input v-model="draftValues['合同金额']" data-testid="draft-合同金额" required /></label>
            <label class="create-field"><span>签署日期</span>
              <input v-model="draftValues['签署日期']" data-testid="draft-签署日期" /></label>
            <label class="create-field"><span>业务地区</span>
              <input v-model="draftValues['业务地区']" data-testid="draft-业务地区" /></label>
            <label class="create-field"><span>备注说明</span>
              <input v-model="draftValues['备注说明']" data-testid="draft-备注说明" /></label>
          </div>

          <div v-if="consumeResult" class="consume-feedback" :data-testid="`consume-feedback-${consumeResult.code ?? 'result'}`">
            <p class="feedback-message" :class="consumeResult.ok ? 'reason-ok' : 'reason-bad'">{{ consumeResult.message }}</p>
            <div v-if="consumeResult.drift" class="drift-panel" data-testid="drift-panel">
              <h4>模板条件调整（版本漂移）</h4>
              <ul>
                <li v-for="change in consumeResult.drift.changes" :key="change.code">
                  「{{ change.label }}」：{{ formatChangeValue(change.before, change.field) }}
                  → {{ formatChangeValue(change.after, change.field) }}（{{ consumeResult.drift?.bound_version }}
                  → {{ consumeResult.drift?.current_version }}）
                </li>
              </ul>
              <p v-if="consumeResult.drift.current_exclusion_reasons.length" class="reason-bad">
                按当前条件复核：{{ consumeResult.drift.current_exclusion_reasons.join('；') }}
              </p>
              <p class="muted">业务录入仍保留在上方表单中；确认按凭证评估时的版本与事实继续，可重试原创建。</p>
            </div>
          </div>

          <div class="page-actions">
            <button class="btn" type="button" @click="closeDraft">取消</button>
            <button v-if="consumeResult?.code === 'TEMPLATE_VERSION_DRIFT'" class="btn primary"
                    data-testid="retry-drift-ack" type="button" :disabled="submitting"
                    @click="submitDraft(true)">
              {{ submitting ? '提交中…' : '已知悉调整，按原评估版本重试创建' }}
            </button>
            <button v-else class="btn primary" data-testid="submit-draft" type="submit" :disabled="submitting">
              {{ submitting ? '校验并创建中…' : '校验凭证并创建草稿' }}
            </button>
          </div>
        </template>
      </form>
    </div>

    <!-- 草稿适用依据抽屉：定位规则原文与版本历史 -->
    <div v-if="basisData" class="modal-backdrop" data-testid="basis-modal" @click.self="basisData = null">
      <div class="modal modal-wide">
        <h3>合同草稿适用依据复核</h3>
        <template v-if="basisData.ok && basisData.contract">
          <p class="modal-context">
            合同 {{ basisData.contract['登记编号'] }}「{{ basisData.contract['合同名称'] }}」
            ｜绑定模板版本 <strong>{{ basisData.bound_version }}</strong>
            ｜凭证 {{ (basisData.basis as Record<string, unknown> | undefined)?.['凭证编号'] ?? '—' }}
          </p>
          <h4>适用规则原文（评估时绑定版本快照）</h4>
          <blockquote v-for="(rule, idx) in basisRules" :key="idx" class="rule-source basis-source">
            <span class="source-label">{{ rule.name }}（{{ rule.code }}）</span>{{ rule.source_text }}
          </blockquote>
          <h4>模板版本变更历史</h4>
          <div class="table-scroll">
            <table class="data-table">
              <thead><tr><th>版本</th><th>变更字段</th><th>变更前</th><th>变更后</th><th>操作人</th><th>时间</th></tr></thead>
              <tbody>
                <tr v-for="h in basisData.template_evidence?.version_history ?? []" :key="String(h.id)">
                  <td>{{ h['原版本号'] }} → {{ h['版本号'] }}</td>
                  <td>{{ h['变更字段'] }}</td>
                  <td class="history-text">{{ h['变更前原文'] ?? h['变更前'] }}</td>
                  <td class="history-text">{{ h['变更后原文'] ?? h['变更后'] }}</td>
                  <td>{{ h['操作人'] }}</td>
                  <td>{{ h['变更时间'] }}</td>
                </tr>
                <tr v-if="!(basisData.template_evidence?.version_history?.length)">
                  <td colspan="6" class="empty-state">该模板条件自评估以来没有变更记录。</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="page-actions">
            <button class="btn primary" data-testid="close-basis" type="button" @click="basisData = null">关闭</button>
          </div>
        </template>
        <p v-else class="error-text">{{ basisData.message || '依据读取失败' }}</p>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  consumeCredential,
  fetchContractBasis,
  issueCredential,
  listCredentials,
  searchApplicable,
  updateTemplateConditions,
  type ConsumeResult,
  type ContractBasisResponse,
  type Credential,
  type RuleCheck,
  type SearchReport,
} from '@/api/applicability'

const DEFAULT_FACTS: Record<string, string> = {
  contract_type: '采购',
  region: '华北',
  amount: '800000',
  party: '华北采购供应链有限公司',
}

const facts = reactive<Record<string, string>>({ ...DEFAULT_FACTS })
const report = ref<SearchReport | null>(null)
const searching = ref(false)
const searchError = ref('')
const issuingId = ref<number | null>(null)
const issueNotice = ref('')

const credentials = ref<Credential[]>([])
const expandedCred = ref<number | null>(null)

const quotaTemplateId = ref<number>(2)
const quotaValue = ref('600000')
const quotaActor = ref('李法务（模板负责人）')
const updatingQuota = ref(false)
const quotaMessage = ref('')
const quotaOk = ref(false)

const draftCred = ref<Credential | null>(null)
const draftValues = reactive<Record<string, string>>({})
const submitting = ref(false)
const consumeResult = ref<ConsumeResult | null>(null)

const basisData = ref<ContractBasisResponse | null>(null)

const basisRules = computed<RuleCheck[]>(() => {
  const basis = basisData.value?.basis
  if (basis && Array.isArray(basis['适用规则'])) {
    return basis['适用规则'] as RuleCheck[]
  }
  return []
})

function today(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function money(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  const num = typeof value === 'number' ? value : Number(String(value).replace(/[^\d.]/g, ''))
  if (Number.isFinite(num)) return num.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
  return String(value)
}

function displayActual(actual: unknown): string {
  if (actual === null || actual === undefined || actual === '') return '未提供'
  return String(actual)
}

function displayExpected(rule: RuleCheck): string {
  const value = rule.value
  if (Array.isArray(value)) return value.join('、')
  if (rule.field === 'amount') return `≤ ${money(value)} 元`
  return value === null || value === undefined ? '—' : String(value)
}

function stateClass(passed: boolean | null): string {
  return passed === true ? 'state-ok' : passed === false ? 'state-bad' : 'state-pending'
}

function stateText(passed: boolean | null): string {
  return passed === true ? '通过' : passed === false ? '不匹配' : '待校验'
}

function formatChangeValue(value: unknown, field: string): string {
  if (field === 'amount') return `${money(value)} 元`
  if (Array.isArray(value)) return value.join('、')
  return value === null || value === undefined ? '—' : String(value)
}

function formatAttemptValues(values: Record<string, unknown>): string {
  return Object.entries(values)
    .filter(([key]) => ['合同名称', '签约主体', '合同金额', '业务地区'].includes(key))
    .map(([key, value]) => `${key}=${String(value)}`)
    .join('；')
}

async function runSearch(): Promise<void> {
  searching.value = true
  searchError.value = ''
  try {
    const payload: Record<string, string> = {}
    for (const [key, value] of Object.entries(facts)) {
      if (value && value.trim()) payload[key] = value.trim()
    }
    report.value = await searchApplicable(payload)
    if (report.value.candidates.length && !report.value.candidates.some((c) => c.template_id === quotaTemplateId.value)) {
      quotaTemplateId.value = report.value.candidates[0].template_id
    }
  } catch (error) {
    searchError.value = error instanceof Error ? error.message : '模板条件检索失败'
  } finally {
    searching.value = false
  }
}

function resetScenario(): void {
  Object.assign(facts, DEFAULT_FACTS)
  quotaTemplateId.value = 2
  quotaValue.value = '600000'
  quotaMessage.value = ''
  issueNotice.value = ''
  void runSearch()
}

async function issueCredentialFor(templateId: number): Promise<void> {
  issuingId.value = templateId
  issueNotice.value = ''
  try {
    const payload: Record<string, string> = {}
    for (const [key, value] of Object.entries(facts)) {
      if (value && value.trim()) payload[key] = value.trim()
    }
    const result = await issueCredential({ template_id: templateId, facts: payload, issued_by: '业务人员' })
    if (result.ok) {
      issueNotice.value = result.message
      await refreshCredentials()
    } else {
      searchError.value = result.message
    }
  } catch (error) {
    searchError.value = error instanceof Error ? error.message : '凭证签发失败'
  } finally {
    issuingId.value = null
  }
}

async function refreshCredentials(): Promise<void> {
  try {
    credentials.value = await listCredentials()
  } catch {
    // 台账刷新失败不阻断主流程，下次操作会重试
  }
}

async function updateQuota(): Promise<void> {
  updatingQuota.value = true
  quotaMessage.value = ''
  try {
    const cap = Number(String(quotaValue.value).replace(/[^\d.]/g, '')) || quotaValue.value
    const result = await updateTemplateConditions(quotaTemplateId.value, {
      changes: { 采购上限: cap },
      actor: quotaActor.value || '模板负责人',
      reason: '负责人调整采购上限',
    })
    quotaOk.value = Boolean(result.ok)
    quotaMessage.value = result.message
    await runSearch()
  } catch (error) {
    quotaOk.value = false
    quotaMessage.value = error instanceof Error ? error.message : '条件更新失败'
  } finally {
    updatingQuota.value = false
  }
}

function toggleAttempts(credId: number): void {
  expandedCred.value = expandedCred.value === credId ? null : credId
}

function openDraft(cred: Credential): void {
  draftCred.value = cred
  consumeResult.value = null
  Object.keys(draftValues).forEach((key) => delete draftValues[key])
  draftValues['合同名称'] = `${cred.业务地区 || '华北'}采购业务合同-${cred.凭证编号}`
  draftValues['签约主体'] = cred.签约方 || facts.party
  draftValues['合同金额'] = String(cred.合同金额 ?? facts.amount ?? '')
  draftValues['签署日期'] = today()
  draftValues['业务地区'] = cred.业务地区 || facts.region
  draftValues['备注说明'] = ''
}

function closeDraft(): void {
  draftCred.value = null
  consumeResult.value = null
  void refreshCredentials()
}

async function submitDraft(acknowledgeDrift: boolean): Promise<void> {
  if (!draftCred.value) return
  submitting.value = true
  try {
    const values: Record<string, string> = {}
    for (const [key, value] of Object.entries(draftValues)) {
      if (value !== '' && value !== null && value !== undefined) values[key] = String(value)
    }
    consumeResult.value = await consumeCredential(draftCred.value.凭证编号, values, {
      acknowledge_drift: acknowledgeDrift,
    })
    if (consumeResult.value.ok) {
      await refreshCredentials()
      draftCred.value = credentials.value.find((c) => c.凭证编号 === draftCred.value?.凭证编号) ?? draftCred.value
    }
  } catch (error) {
    consumeResult.value = {
      ok: false,
      code: 'REQUEST_FAILED',
      message: error instanceof Error ? error.message : '凭证消费请求失败',
    }
  } finally {
    submitting.value = false
  }
}

async function openBasis(contractId: number): Promise<void> {
  basisData.value = null
  try {
    basisData.value = await fetchContractBasis(contractId)
  } catch (error) {
    basisData.value = { ok: false, message: error instanceof Error ? error.message : '依据读取失败' }
  }
}

onMounted(() => {
  void runSearch()
  void refreshCredentials()
})
</script>

<style scoped>
.fact-form {
  align-items: flex-end;
}
.banner {
  background: #fff;
  border: 1px solid var(--border);
  border-left: 4px solid var(--brand);
  border-radius: 8px;
  padding: 10px 14px;
  font-size: 13px;
  line-height: 1.7;
  margin: 10px 0;
}
.banner.info { color: #234; }
.banner.error { border-left-color: #b42318; color: #b42318; background: #fef3f2; }
.candidate-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
  gap: 14px;
  margin: 14px 0 22px;
}
.candidate-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.candidate-card.is-usable { border-top: 4px solid #16a34a; }
.candidate-card.is-excluded { border-top: 4px solid #dc2626; opacity: 0.96; }
.candidate-head { display: flex; justify-content: space-between; gap: 10px; align-items: flex-start; }
.candidate-head h3 { margin: 0; font-size: 17px; line-height: 1.4; }
.candidate-meta { margin: 4px 0 0; font-size: 12px; color: var(--muted); }
.version-tag {
  display: inline-block;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 12px;
  background: #e6ede7;
  color: #344e40;
  border-radius: 4px;
  padding: 1px 6px;
  margin-left: 6px;
}
.badge {
  display: inline-block;
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.badge-ok { background: #dcfce7; color: #166534; }
.badge-bad { background: #fee2e2; color: #991b1b; }
.badge-info { background: #e0e7ff; color: #3730a3; }
.rule-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.rule-item { border: 1px dashed var(--border); border-radius: 8px; padding: 8px 10px; background: #fafcfb; }
.rule-line { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 13px; }
.rule-state { border-radius: 4px; padding: 1px 7px; font-size: 12px; font-weight: 700; }
.state-ok { background: #dcfce7; color: #166534; }
.state-bad { background: #fee2e2; color: #991b1b; }
.state-pending { background: #fef9c3; color: #854d0e; }
.rule-fact { color: var(--muted); font-size: 12px; }
.rule-reason { margin: 6px 0 0; font-size: 12.5px; line-height: 1.6; }
.reason-ok { color: #166534; }
.reason-bad { color: #991b1b; }
.rule-source {
  margin: 8px 0 0;
  padding: 8px 10px;
  background: #f1f5f9;
  border-left: 3px solid #708c70;
  border-radius: 4px;
  font-size: 12.5px;
  line-height: 1.7;
  color: #334155;
}
.source-label {
  display: block;
  font-size: 11px;
  font-weight: 700;
  color: #50665e;
  letter-spacing: 0.08em;
  margin-bottom: 2px;
}
.candidate-actions { margin-top: auto; }
.exclusion-box {
  background: #fef3f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
  padding: 8px 12px;
  font-size: 12.5px;
  color: #991b1b;
}
.exclusion-box ul { margin: 4px 0 0; padding-left: 18px; }
.quota-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
  margin: 18px 0;
}
.quota-panel h3, .credential-section h3 { margin: 0 0 10px; font-size: 16px; }
.quota-form { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; }
.quota-form .filter-item { min-width: 180px; }
.quota-form select, .quota-form input {
  font: inherit; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; min-width: 160px;
}
.credential-section { margin-top: 22px; }
.section-head { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.muted { color: var(--muted); font-size: 12.5px; }
.attempt-panel { margin: 12px 0 4px; }
.attempt-panel h4 { margin: 0 0 8px; font-size: 14px; }
.attempt-msg { max-width: 360px; font-size: 12px; line-height: 1.6; }
.attempt-values { max-width: 280px; font-size: 12px; color: #334155; }
.modal-wide { width: min(860px, 100%); }
.modal-context { font-size: 13px; color: #334155; line-height: 1.7; background: #f6f8f7; padding: 8px 12px; border-radius: 8px; }
.draft-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 14px; }
.draft-grid .create-field:last-child { grid-column: 1 / -1; }
.consume-feedback { margin: 10px 0; }
.feedback-message { font-size: 13px; line-height: 1.7; }
.drift-panel {
  margin-top: 8px;
  border: 1px solid #f0c36d;
  background: #fffbeb;
  border-radius: 8px;
  padding: 10px 14px;
  font-size: 13px;
  line-height: 1.7;
}
.drift-panel h4 { margin: 0 0 6px; color: #92400e; }
.drift-panel ul { margin: 0 0 6px; padding-left: 18px; }
.success-panel {
  background: #f0fdf4;
  border: 1px solid #86efac;
  border-radius: 8px;
  padding: 12px 14px;
  font-size: 13.5px;
  line-height: 1.8;
}
.basis-source { margin-bottom: 10px; }
.history-text { max-width: 320px; font-size: 12px; line-height: 1.6; color: #334155; }
@media (max-width: 720px) {
  .candidate-grid { grid-template-columns: 1fr; }
  .draft-grid { grid-template-columns: 1fr; }
}
</style>
