const labels: Record<string, string> = {
  PRIORITIZE: 'Prioritize',
  INVESTIGATE: 'Investigate',
  DEPRIORITIZE: 'Deprioritize',
  INSUFFICIENT_EVIDENCE: 'Insufficient evidence',
  NEEDS_IDENTITY: 'Needs identification',
  COLLECTION_INCOMPLETE: 'Collection incomplete',
  UNCERTAIN: 'Unconfirmed request',
  INVALID_OUTPUT: 'Invalid output',
  PROVIDER_ERROR: 'Provider error',
  EVALUATING: 'Evaluating',
  DEFERRED: 'Deferred',
  PRE_DISPATCH: 'Before dispatch',
  workflow_dispatch: 'Manual',
  'cron-job.org': 'External timer',
  schedule: 'Scheduled',
}
export const label = (value: string) =>
  labels[value] ??
  (value ? value.charAt(0).toUpperCase() + value.slice(1).toLowerCase().replaceAll('_', ' ') : '—')

const full = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
const short = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
})
const precise = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
})
export function formatTime(value?: string | null, compact: boolean | 'seconds' = false) {
  if (!value || Number.isNaN(Date.parse(value))) return '—'
  return (compact === 'seconds' ? precise : compact ? short : full).format(new Date(value))
}

export function plural(n: number, single: string, many = single + 's') {
  return n.toLocaleString() + ' ' + (n === 1 ? single : many)
}

export function initials(name: string) {
  const parts = name.match(/[\p{L}\p{N}]+/gu) ?? []
  return (
    parts.length === 1
      ? Array.from(parts[0] ?? '')
          .slice(0, 2)
          .join('')
      : parts
          .slice(0, 2)
          .map((w) => Array.from(w)[0])
          .join('')
  ).toUpperCase()
}
