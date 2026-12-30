import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  FileSpreadsheet,
  SlidersHorizontal,
  Search,
  SearchX,
  X,
} from 'lucide-react'
import { headings, type useCompanies } from '../components/companies/useCompanies'
import { Confidence, Fit, Monogram } from '../components/ui/Decision'
import { formatTime, label, plural, relativeTime } from '../lib/format'
import type { Company } from '../types'

type Controls = ReturnType<typeof useCompanies>
interface Props {
  asOf: number
  controls: Controls
  selected: string | null
  open: (id: string) => void
}

const explanations: Record<string, string> = {
  COLLECTION_INCOMPLETE: 'More public evidence needed',
  NEEDS_IDENTITY: 'Confirm the official website',
  EVALUATING: 'Review in progress',
  PROVIDER_ERROR: 'No decision · provider unavailable',
  INVALID_OUTPUT: 'No decision · response rejected',
  UNCERTAIN: 'Request outcome unknown',
  INSUFFICIENT_EVIDENCE: 'No supported dataset',
}

function ResultsRow({
  item,
  asOf,
  open,
  selected,
}: {
  item: Company
  asOf: number
  open: Props['open']
  selected: boolean
}) {
  const name = item.company
  const count = item.opportunity_count
  return (
    <tr
      className="research-row"
      data-selected={selected}
      onClick={(event) => {
        if (
          event.ctrlKey ||
          event.metaKey ||
          event.altKey ||
          event.shiftKey ||
          window.getSelection()?.toString()
        )
          return
        event.preventDefault()
        event.currentTarget.querySelector('a')?.focus({ preventScroll: true })
        if (!selected) open(item.id)
      }}
    >
      <td className="identity">
        <div className="flex min-w-0 items-center gap-3">
          <Monogram name={name} />
          <div className="min-w-0">
            <a
              href={'/?company=' + encodeURIComponent(item.id)}
              className="company-link"
              aria-current={selected ? 'true' : undefined}
              title={'Updated ' + formatTime(item.updated_at)}
            >
              {name}
            </a>
            <div className="fine">{item.domain || 'No verified domain'}</div>
          </div>
        </div>
      </td>
      <td className="dataset">
        {item.primary.dataset || (
          <span className="text-muted">{explanations[item.status] || '—'}</span>
        )}
      </td>
      <td className="decision">
        <Fit value={item.primary.fit || item.status} />
      </td>
      <td className="level">
        <span className="mobile-key">Confidence</span>
        <Confidence value={item.primary.confidence} />
      </td>
      <td className="opportunities">
        <span className="desktop-count">{count}</span>
        <span className="mobile-key">{plural(count, 'opportunity', 'opportunities')}</span>
      </td>
      <td className="updated">
        <span className="mobile-key">Updated </span>
        <time dateTime={item.updated_at} title={formatTime(item.updated_at)}>
          {relativeTime(item.updated_at, asOf)}
        </time>
      </td>
      <td className="chevron">
        <ChevronRight size={19} aria-hidden />
      </td>
    </tr>
  )
}

function FilterBar({ controls: c }: { controls: Controls }) {
  return (
    <div className="fit-tabs" role="group" aria-label="Primary fit">
      {c.stats.filters.map(({ value, count }) => {
        const text = value === 'Needs review' ? value : label(value)
        return (
          <button
            key={value}
            type="button"
            title={value === 'INSUFFICIENT_EVIDENCE' || value === 'Needs review' ? text : undefined}
            aria-pressed={c.fit === value}
            onClick={() => c.setFit(value)}
          >
            <span className="fit-name">{text}</span>
            {value === 'INSUFFICIENT_EVIDENCE' && <span className="short-name">Insufficient</span>}
            {value === 'Needs review' && <span className="short-name">Review</span>}
            <span className="fit-count">{count}</span>
          </button>
        )
      })}
    </div>
  )
}

export function Companies({ asOf, controls: c, selected, open }: Props) {
  const total = c.stats.filters[0]!.count
  const count = c.filtered
    ? c.visible.reduce((sum, row) => sum + row.opportunity_count, 0)
    : c.stats.opportunities
  return (
    <section className="company-panel" aria-label="Companies">
      <FilterBar controls={c} />
      <div className="company-tools">
        <div className="inputs">
          <label className="relative flex min-w-0 flex-1 items-center">
            <Search
              aria-hidden
              size={21}
              className="pointer-events-none absolute left-4 text-muted"
            />
            <input
              className="input search"
              type="search"
              aria-label="Search companies"
              placeholder="Search companies or datasets"
              value={c.query}
              onChange={(event) => c.setQuery(event.target.value)}
            />
          </label>
          <label className="select">
            <SlidersHorizontal size={20} aria-hidden />
            <select
              aria-label="Confidence"
              value={c.confidence}
              onChange={(event) => c.setConfidence(event.target.value)}
            >
              <option value="">Confidence</option>
              {['HIGH', 'MEDIUM', 'LOW'].map((value) => (
                <option key={value} value={value}>
                  {label(value)}
                </option>
              ))}
            </select>
            <ChevronDown size={18} aria-hidden />
          </label>
        </div>
        <div className="result-summary">
          {c.filtered && (
            <button
              className="inline-flex items-center gap-1 font-medium text-accent hover:underline"
              onClick={c.clear}
            >
              <X size={15} /> Clear filters
            </button>
          )}
          <div className="sort-picker">
            Sort
            <select
              aria-label="Sort companies"
              value={c.order.key}
              onChange={(e) => c.sort(headings[e.target.selectedIndex]!)}
            >
              {headings.map((title) => (
                <option key={title}>{title}</option>
              ))}
            </select>
            <button onClick={() => c.sort(c.order.key)} aria-label="Reverse order">
              {c.order.asc ? <ArrowUp size={16} /> : <ArrowDown size={16} />}
            </button>
          </div>
        </div>
      </div>
      <table className="records companies" aria-label="Company research">
        <thead>
          <tr>
            {headings.map((key) => {
              const ordered = key === c.order.key
              const Icon = c.order.asc ? ArrowUp : ArrowDown
              return (
                <th
                  key={key}
                  scope="col"
                  aria-sort={ordered ? (c.order.asc ? 'ascending' : 'descending') : undefined}
                >
                  <button onClick={() => c.sort(key)}>
                    <span className="sr-only">Sort by </span>
                    {key === 'Opportunities' ? (
                      <>
                        <span className="long-name">{key}</span>
                        <span className="short-name" title={key}>
                          Opps.
                        </span>
                      </>
                    ) : (
                      key
                    )}
                    {ordered && <Icon size={16} aria-hidden />}
                  </button>
                </th>
              )
            })}
            <th aria-label="Open" />
          </tr>
        </thead>
        <tbody id="rows">
          {c.visible.map((item) => (
            <ResultsRow
              asOf={asOf}
              key={item.id}
              item={item}
              selected={item.id === selected}
              open={open}
            />
          ))}
        </tbody>
      </table>
      {!c.visible.length ? (
        <div className="empty" role="status">
          {total ? <SearchX /> : <FileSpreadsheet />}
          <h3>{total ? 'No matching companies' : 'No companies reviewed yet'}</h3>
          <p>
            {total
              ? 'Try a different company, domain or dataset, or clear the filters.'
              : 'Open the Sheet to add a company, then run a scan or wait for the next scheduled check.'}
          </p>
        </div>
      ) : (
        <p role="status" className="totals">
          {c.filtered && c.visible.length + ' of '}
          {plural(total, 'company', 'companies')}
          <span aria-hidden>·</span>
          {plural(count, 'opportunity', 'opportunities')}
          <button
            className="compact-sort"
            aria-label="Sort by Updated"
            onClick={() => c.sort('Updated')}
          >
            Updated{' '}
            {c.order.key === 'Updated' &&
              (c.order.asc ? <ArrowUp size={15} /> : <ArrowDown size={15} />)}
          </button>
        </p>
      )}
    </section>
  )
}
