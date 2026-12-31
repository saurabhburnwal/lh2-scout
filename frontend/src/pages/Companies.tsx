import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronDown,
  ChevronRight,
  FileSpreadsheet,
  Layers3,
  ListFilter,
  Search,
  SearchX,
  X,
} from 'lucide-react'
import { headings, sortOptions, type useCompanies } from '../components/companies/useCompanies'
import { Button } from '../components/ui/Controls'
import { Confidence, Fit } from '../components/ui/Decision'
import { formatTime, initials, label, plural } from '../lib/format'
import type { Company } from '../types'

type Controls = ReturnType<typeof useCompanies>
interface Props {
  sheetRows?: number
  controls: Controls
  total: number
  selected: string | null
  open: (id: string) => void
  sheet: () => void
}

const explanations: Record<string, string> = {
  COLLECTION_INCOMPLETE: 'More public evidence needed',
  NEEDS_IDENTITY: 'Confirm the official website',
  EVALUATING: 'Review in progress',
  PROVIDER_ERROR: 'Provider error · no decision',
  DEFERRED: 'Evidence saved · awaiting assessment',
  PRE_DISPATCH: 'No request sent',
  INVALID_OUTPUT: 'No decision · response rejected',
  UNCERTAIN: 'Request outcome unknown',
  INSUFFICIENT_EVIDENCE: 'No supported dataset',
}

function missingDataset(item: Company) {
  if (item.category === 'abstention') return 'Grounded abstention'
  if (item.next_eligible && (item.status === 'PROVIDER_ERROR' || item.status === 'DEFERRED')) {
    const action = item.status === 'PROVIDER_ERROR' ? 'Retry eligible' : 'Next eligible'
    return action + ' · ' + formatTime(item.next_eligible, true)
  }
  return explanations[item.status] || '—'
}

function ResultsRow({
  item,
  open,
  selected,
}: {
  item: Company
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
        open(item.id)
      }}
    >
      <td className="identity">
        <div className="flex min-w-0 items-center gap-3">
          <span className="initials" data-shade={name.charCodeAt(0) % 5} aria-hidden>
            {initials(name)}
          </span>
          <div className="min-w-0">
            <a
              href={'/?company=' + encodeURIComponent(item.id)}
              className="company-link inline-flex max-w-full items-center"
            >
              <span className="min-w-0">{name}</span>
              <ChevronRight
                size={14}
                aria-hidden
                className="ml-1 inline text-muted min-[761px]:hidden"
              />
            </a>
            <div className="fine mt-0.5">{item.domain || 'No verified domain'}</div>
          </div>
        </div>
      </td>
      <td className="dataset">
        {item.primary.dataset || (
          <span className="text-muted">{missingDataset(item)}</span>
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
        <span className="desktop-count">
          <Layers3 size={15} className="text-muted" aria-hidden />
          {count}
        </span>
        <span className="mobile-key">{plural(count, 'opportunity', 'opportunities')}</span>
      </td>
      <td className="updated">
        <span className="mobile-key">Updated </span>
        <time dateTime={item.updated_at} title={formatTime(item.updated_at)}>
          {formatTime(item.updated_at, true)}
        </time>
      </td>
      <td className="chevron">
        <ChevronRight size={16} aria-hidden />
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
            aria-description={
              value === 'INSUFFICIENT_EVIDENCE' || value === 'Needs review' ? text : undefined
            }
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

export function Companies({ controls: c, total, selected, open, sheet, sheetRows }: Props) {
  return (
    <section className="surface company-panel" aria-labelledby="list-title">
      <div className="table-tools">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 id="list-title" className="section-heading">
            Companies
          </h2>
          <span className="text-[13px] text-muted">·</span>
          <span className="totals text-[13px] text-muted" role="status">
            {c.filtered
              ? c.visible.length + ' of ' + plural(total, 'company', 'companies')
              : plural(c.stats.opportunities, 'opportunity', 'opportunities')}
            {sheetRows != null && <span> · {plural(sheetRows, 'Sheet row')}</span>}
          </span>
          {(c.order.key !== 'Best fit' || !c.order.asc) && (
            <button
              className="hidden text-[13px] font-medium text-accent hover:underline min-[981px]:inline-flex"
              onClick={() => c.sort('Best fit')}
            >
              Restore best fit
            </button>
          )}
        </div>
        <div className="inputs">
          <label className="relative flex min-w-0 flex-1 items-center">
            <Search
              aria-hidden
              size={16}
              className="pointer-events-none absolute left-3 text-muted"
            />
            <input
              className="input search"
              type="search"
              aria-label="Search companies"
              placeholder="Company or dataset"
              value={c.query}
              onChange={(event) => c.setQuery(event.target.value)}
            />
          </label>
          <label className="select">
            <ListFilter size={15} aria-hidden />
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
            <ChevronDown size={14} aria-hidden />
          </label>
        </div>
      </div>
      <FilterBar controls={c} />
      <div className={'result-summary' + (c.filtered ? ' has-filter' : '')}>
        {c.fit === 'Needs review' && c.issues.length > 1 && (
          <label className="select">
            <ListFilter size={15} aria-hidden />
            <select
              aria-label="Review status"
              value={c.issue}
              onChange={(event) => c.setIssue(event.target.value)}
            >
              <option value="">All review statuses</option>
              {c.issues.map((value) => (
                <option key={value} value={value}>
                  {label(value)}
                </option>
              ))}
            </select>
            <ChevronDown size={14} aria-hidden />
          </label>
        )}
        {c.filtered && (
          <button
            className="text-accent inline-flex items-center gap-1 font-medium hover:underline"
            onClick={c.clear}
          >
            <X size={13} />
            Clear filters
          </button>
        )}
        {!c.filtered && <span className="mobile-key">{plural(total, 'company', 'companies')}</span>}
        <div className="sort-picker">
          Sort
          <select
            aria-label="Sort companies"
            value={c.order.key}
            onChange={(e) => c.sort(sortOptions[e.target.selectedIndex]!)}
          >
            {sortOptions.map((title) => (
              <option key={title}>{title}</option>
            ))}
          </select>
          <button onClick={() => c.sort(c.order.key)} aria-label="Reverse order">
            {c.order.asc ? <ArrowUp size={16} /> : <ArrowDown size={16} />}
          </button>
        </div>
      </div>
      <table className="records companies" aria-label="Company research">
        <thead>
          <tr>
            {headings.map((key) => {
              const ordered = key === c.order.key
              const Icon = ordered ? (c.order.asc ? ArrowUp : ArrowDown) : ArrowUpDown
              return (
                <th
                  key={key}
                  scope="col"
                  aria-sort={ordered ? (c.order.asc ? 'ascending' : 'descending') : 'none'}
                >
                  <button onClick={() => c.sort(key)} aria-label={'Sort by ' + key}>
                    {key}
                    <Icon size={13} aria-hidden />
                  </button>
                </th>
              )
            })}
            <th aria-label="Open" />
          </tr>
        </thead>
        <tbody id="rows">
          {c.visible.map((item) => (
            <ResultsRow key={item.id} item={item} selected={item.id === selected} open={open} />
          ))}
        </tbody>
      </table>
      {!c.visible.length && (
        <div className="empty">
          {total ? <SearchX /> : <FileSpreadsheet />}
          <h3>{total ? 'No matching companies' : 'No companies reviewed yet'}</h3>
          <p>
            {total
              ? 'Try a different company, domain or dataset, or clear the filters.'
              : 'Add a company in Google Sheets and run a scan or wait for the next scheduled check.'}
          </p>
          {!total && <Button onClick={sheet}>Open Sheet</Button>}
        </div>
      )}
    </section>
  )
}
