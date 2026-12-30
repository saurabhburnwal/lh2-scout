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
  workflow_dispatch: 'Manual',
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
export function formatTime(value?: string | null, compact = false) {
  if (!value || Number.isNaN(Date.parse(value))) return '—'
  return (compact ? short : full).format(new Date(value))
}

export function plural(n: number, single: string, many = single + 's') {
  return n.toLocaleString() + ' ' + (n === 1 ? single : many)
}

export function relativeTime(value: string, asOf: number) {
  if (!value) return '—'
  const minutes = Math.floor((asOf - Date.parse(value)) / 60000)
  if (minutes < 0 || minutes >= 1440 || !Number.isFinite(minutes)) return formatTime(value, true)
  if (minutes < 1) return 'Just now'
  if (minutes < 60) return minutes + ' min ago'
  return Math.floor(minutes / 60) + ' hr ago'
}
