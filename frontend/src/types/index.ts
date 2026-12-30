export type FitValue = 'PRIORITIZE' | 'INVESTIGATE' | 'DEPRIORITIZE'
export type ConfidenceValue = 'HIGH' | 'MEDIUM' | 'LOW'
export interface Fact {
  claim: string
  evidence_ids: string[]
}

export interface Scorecard {
  score: number
  covered_weight: number
  factors: {
    key: string
    label: string
    state: 'supported' | 'partial' | 'unknown' | 'restricted'
    weight: number
    reason: string
    evidence_ids: string[]
  }[]
  blockers: string[]
}

export interface Opportunity {
  dataset: string
  workflow: string
  ai_task: string
  fit: FitValue
  confidence: ConfidenceValue
  confidence_reason: string
  facts: Fact[]
  rationale: string
  limitation: string
  follow_up: string
  adjustments: string[]
  review_flags: string[]
  original_fit: FitValue
  original_confidence: ConfidenceValue
  original_confidence_reason?: string
  scorecard?: Scorecard | null
}

export interface Evidence {
  id: string
  publisher: string
  url: string
  passage: string
  source_group: string
  method: 'playwright' | 'http'
  fetched_at: string
  interaction: string | null
  content_hash: string
}

export interface Company {
  id: string
  company: string
  domain: string
  country: string
  status: string
  reason: string
  updated_at: string
  category?: string
  scope?: 'unfiltered' | 'current' | 'historical'
  next_action?: string
  next_eligible?: string | null
  collection?: { stage?: string; visits?: number; browser_visits?: number; searches?: number }
  opportunity_count: number
  primary: {
    dataset: string
    fit: FitValue | 'INSUFFICIENT_EVIDENCE' | ''
    confidence: ConfidenceValue | ''
    why: string
    follow_up: string
    evidence_ids: string[]
  }
}

// Older snapshots have only the request count. Missing counters aren't zeros.
interface GenerationCounts {
  successful_generations?: number | null
  validated_assessments?: number | null
}

interface Attempt {
  attempt_no: number
  state: string
  http_status: number | null
  dispatched_at: string | null
  error_kind?: string | null
}

export interface CompanyDetail extends Company {
  prose_review?: number[]
  opportunities: Opportunity[]
  primary_index: number | null
  abstention: { reason: string; evidence_ids: string[]; follow_up: string } | null
  evidence: Evidence[]
  model: (GenerationCounts & {
    owner: string
    requests: number
    model: string
    state: string
    dispatched_at: string | null
    received_at: string | null
    attempts?: Attempt[]
    retry_eligible?: boolean
    next_retry?: string | null
  }) | null
}

// Dispatch accepts a run before it has a local row or any counters.
export interface Run extends GenerationCounts {
  id: string
  url?: string
  trigger: string
  source?: 'cron-job.org'
  started_at?: string
  ended_at?: string | null
  status: 'running' | 'queued' | 'complete' | 'failed'
  stage?: string
  revision?: string
  new_rows?: number
  deferred?: number
  skipped?: number
  failed?: number
  synced?: number
  model_calls?: number
  opportunities?: number
  error?: string | null
}

export interface Workspace {
  companies: Company[]
  runs: Run[]
  last_schedule: Run | null
  last_clean_schedule?: Run | null
  last_completed?: Run | null
  schedule?: string
  scope?: 'unfiltered' | 'current' | 'awaiting_snapshot'
  sheet_row_count?: number | null
  history: Run[]
}
