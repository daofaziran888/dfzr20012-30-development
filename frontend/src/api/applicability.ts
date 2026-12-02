/** 模板适用条件检索、适用凭证签发/消费与依据复核接口封装。 */
import { request } from './client'
import { listEntries } from './backend-service'
import type { EntryRow, PageResult } from '@/data/types'

export type RuleCheck = {
  code: string
  name: string
  field: string
  operator: string
  value: unknown
  source_text: string
  actual: unknown
  passed: boolean | null
  reason: string
}

export type Candidate = {
  template_id: number
  template_name: string
  contract_type: string
  version: string
  status: string
  active: boolean
  owner?: string
  registration_no?: string
  eligible: boolean
  fully_verified?: boolean
  rules: RuleCheck[]
  reasons: string[]
  exclusion_reasons: string[]
  pending_reasons?: string[]
}

export type SearchReport = {
  ok: boolean
  message: string
  facts: Record<string, unknown>
  total_candidates: number
  usable_count: number
  candidates: Candidate[]
  usable: Candidate[]
}

export type SubmitAttempt = {
  seq: number
  time: string
  ok: boolean
  code: string
  message: string
  values: Record<string, unknown>
  draft_id?: number
  drift_acknowledged?: boolean
}

export type Credential = EntryRow & {
  凭证编号: string
  模板ID: number
  模板名称: string
  模板版本: string
  合同类型: string
  业务地区: string
  合同金额: number | string
  签约方: string
  状态: string
  签发人: string
  签发时间: string
  关联合同: string
  关联合同ID?: number | null
  关联合同编号?: string
  适用规则: RuleCheck[]
  适用原因: string[]
  提交记录: SubmitAttempt[]
}

export type DriftChange = {
  code: string
  name: string
  label: string
  field: string
  before: unknown
  after: unknown
  before_text: string
  after_text: string
  change: string
}

export type Drift = {
  bound_version: string
  current_version: string
  version_changed: boolean
  changes: DriftChange[]
  current_eligible: boolean
  current_exclusion_reasons: string[]
  message: string
}

export type ConsumeResult = {
  ok: boolean
  code?: string
  message: string
  reasons?: string[]
  credential?: Credential
  draft?: EntryRow | null
  basis?: Record<string, unknown>
  drift?: Drift | null
  current_evaluation?: Candidate
  submitted?: Record<string, string>
  retryable?: boolean
  needs_acknowledgement?: boolean
}

export type EvidenceResponse = {
  ok: boolean
  message?: string
  template?: EntryRow
  current_version?: string
  current_rules?: RuleCheck[]
  version_history?: EntryRow[]
}

export type ContractBasisResponse = {
  ok: boolean
  message?: string
  contract?: EntryRow
  basis?: Record<string, unknown>
  rule_texts?: string
  bound_version?: string
  template_evidence?: EvidenceResponse
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T
}

export function searchApplicable(facts: Record<string, string>): Promise<SearchReport> {
  return postJson<SearchReport>('/api/template/applicable', { facts })
}

export function issueCredential(body: {
  template_id: number
  facts: Record<string, string>
  issued_by?: string
  remark?: string
}): Promise<ConsumeResult> {
  return postJson<ConsumeResult>('/api/template_credential/issue', body)
}

export function consumeCredential(
  ref: string,
  values: Record<string, string>,
  options: { acknowledge_drift?: boolean; strict_current?: boolean } = {},
): Promise<ConsumeResult> {
  return postJson<ConsumeResult>(
    `/api/template_credential/${encodeURIComponent(ref)}/consume`,
    { values, ...options },
  )
}

export function updateTemplateConditions(
  templateId: number,
  body: { changes?: Record<string, unknown>; actor?: string; reason?: string; 采购上限?: number | string },
): Promise<{ ok: boolean; message: string; old_version?: string; new_version?: string }> {
  return postJson(`/api/template/${templateId}/conditions`, body)
}

export async function fetchCredential(ref: string): Promise<{ ok: boolean; credential?: Credential; message?: string }> {
  const response = await request(`/api/template_credential/${encodeURIComponent(ref)}`)
  return (await response.json()) as { ok: boolean; credential?: Credential; message?: string }
}

export async function fetchContractBasis(contractId: number): Promise<ContractBasisResponse> {
  const response = await request(`/api/contract/${contractId}/basis`)
  return (await response.json()) as ContractBasisResponse
}

export async function listCredentials(): Promise<Credential[]> {
  const page: PageResult = await listEntries('template_credential', { size: '200' } as Record<string, string>)
  return page.items as Credential[]
}
