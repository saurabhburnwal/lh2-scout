import { useMemo, useState } from 'react'
import type { Company } from '../../types'

export const filters = [
  'All',
  'PRIORITIZE',
  'INVESTIGATE',
  'DEPRIORITIZE',
  'INSUFFICIENT_EVIDENCE',
  'Needs review',
] as const
export type Filter = (typeof filters)[number]
export const headings = [
  'Company',
  'Primary dataset',
  'Fit',
  'Confidence',
  'Opportunities',
  'Updated',
] as const
export type Heading = (typeof headings)[number]
export const sortOptions = ['Best fit', ...headings] as const
type SortKey = (typeof sortOptions)[number]

const collator = new Intl.Collator('en', { numeric: true, sensitivity: 'base' })
function compare(a: Company, b: Company, key: Heading) {
  switch (key) {
    case 'Company':
      return collator.compare(a.company, b.company)
    case 'Primary dataset':
      return collator.compare(a.primary.dataset, b.primary.dataset)
    case 'Fit':
      return filters.indexOf(category(a)) - filters.indexOf(category(b))
    case 'Confidence': {
      const levels = ['HIGH', 'MEDIUM', 'LOW', '']
      return levels.indexOf(a.primary.confidence) - levels.indexOf(b.primary.confidence)
    }
    case 'Opportunities':
      return a.opportunity_count - b.opportunity_count
    case 'Updated':
      return Date.parse(a.updated_at) - Date.parse(b.updated_at)
  }
}
const category = (row: Company) => row.primary.fit || 'Needs review'
export function useCompanies(data: Company[]) {
  const [query, setQuery] = useState('')
  const [fit, setFit] = useState<Filter>('All')
  const [confidence, setConfidence] = useState('')
  const [issue, setIssue] = useState('')
  const [order, setOrder] = useState<{ key: SortKey; asc: boolean }>({
    key: 'Best fit',
    asc: true,
  })
  const stats = useMemo(
    () => ({
      filters: filters.map((value) => ({
        value,
        count: value === 'All' ? data.length : data.filter((c) => category(c) === value).length,
      })),
      opportunities: data.reduce((sum, row) => sum + row.opportunity_count, 0),
    }),
    [data],
  )

  const visible = useMemo(() => {
    const text = query.trim().toLocaleLowerCase()
    return data
      .filter(
        (row) =>
          (fit === 'All' || category(row) === fit) &&
          (fit !== 'Needs review' || !issue || row.status === issue) &&
          (!confidence || confidence === row.primary.confidence) &&
          [row.company, row.domain, row.primary.dataset].some((field) =>
            field.toLocaleLowerCase().includes(text),
          ),
      )
      .sort((a, b) => {
        // Keep companies with no decision below the ranked categories in both directions.
        if (order.key === 'Best fit' || order.key === 'Fit' || order.key === 'Confidence') {
          const gap = Number(!a.primary.fit) - Number(!b.primary.fit)
          if (gap) return gap
        }
        const difference =
          order.key === 'Best fit'
            ? compare(a, b, 'Fit') || compare(a, b, 'Confidence') || compare(b, a, 'Opportunities')
            : compare(a, b, order.key)
        return difference * (order.asc ? 1 : -1)
      })
  }, [data, order, query, fit, confidence, issue])

  function sort(key: SortKey) {
    setOrder((prev) => ({
      key,
      asc: prev.key === key ? !prev.asc : !['Updated', 'Opportunities'].includes(key),
    }))
  }
  function clear() {
    setQuery('')
    setFit('All')
    setConfidence('')
    setIssue('')
  }
  return {
    query,
    setQuery,
    fit,
    setFit: (value: Filter) => { setIssue(''); setFit(value) },
    issue,
    setIssue,
    issues: Array.from(new Set(data.filter(row => category(row) === 'Needs review').map(row => row.status))),
    confidence,
    setConfidence,
    order,
    sort,
    clear,
    filtered: Boolean(query || confidence || fit !== 'All'),
    stats,
    visible,
  }
}
