import {
  ArrowUpLeft,
  ArrowUpRight,
  ChevronDown,
  ExternalLink,
  Globe,
  MousePointer2,
} from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { formatTime } from '../../lib/format'
import type { Evidence } from '../../types'

export type CitationTarget = { id: string; trigger: HTMLButtonElement }
export type Cite = (target: CitationTarget) => void

function scrollToItem(item: HTMLElement, block: ScrollLogicalPosition) {
  item.scrollIntoView({
    block,
    behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
  })
}

function openSection(id: string) {
  const section = document.getElementById(id)
  if (!(section instanceof HTMLDetailsElement)) return
  section.open = true
  section.querySelector('summary')?.focus({ preventScroll: true })
  scrollToItem(section, 'start')
  return section
}

function publicLink(value: string) {
  try {
    const url = new URL(value)
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password
  } catch {
    return false
  }
}

interface CitationsProps {
  ids: string[]
  sources: Evidence[]
  onCite: Cite
}

export function Citations({ ids, sources, onCite }: CitationsProps) {
  if (!ids.length) return null
  return (
    <span className="citations">
      {ids.map((id) => {
        const source = sources.find((item) => item.id === id)
        if (!source) return <span key={id}>Source {id} unavailable</span>
        return (
          <button
            key={id}
            type="button"
            aria-label={'Show source ' + id + ' ' + source.publisher}
            title={source.publisher}
            aria-controls={`source-${id}`}
            data-citation={id}
            onClick={(event) => onCite({ id, trigger: event.currentTarget })}
          >
            [{id}]
          </button>
        )
      })}
    </span>
  )
}

export function Passage({ source }: { source: Evidence }) {
  const [expanded, setExpanded] = useState(true)
  const passageId = useId()
  return (
    <div className="passage">
      <div className="passage-header">
        <span className="rounded bg-[#cfede0] px-2 text-sm whitespace-nowrap text-accent">
          {source.id}
        </span>
        <span className="publisher">
          {publicLink(source.url) ? (
            <a
              href={source.url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex max-w-full items-center gap-1 hover:underline"
            >
              {source.publisher} <ArrowUpRight size={16} aria-hidden />
            </a>
          ) : (
            source.publisher
          )}
        </span>
        <span className="text-[13px] font-medium whitespace-nowrap text-muted">
          {source.method === 'playwright' ? 'Playwright' : 'HTTP'}
        </span>
        <button
          type="button"
          className="grid size-7 shrink-0 place-items-center rounded hover:bg-tint"
          aria-expanded={expanded}
          aria-controls={passageId}
          aria-label={(expanded ? 'Collapse' : 'Expand') + ' passage ' + source.id}
          onClick={() => setExpanded(!expanded)}
        >
          <ChevronDown size={16} className={expanded ? 'rotate-180' : undefined} aria-hidden />
        </button>
      </div>
      <blockquote hidden={!expanded} id={passageId} className="mt-2 whitespace-pre-wrap">
        {source.passage}
      </blockquote>
    </div>
  )
}

interface ExplorerProps {
  sources: Evidence[]
  target: CitationTarget | null
}

export function EvidenceExplorer({ sources, target }: ExplorerProps) {
  useEffect(() => {
    if (!target) return
    const section = openSection(`source-${target.id}`)
    if (!section) return
    section.dataset.highlighted = 'true'
    const clear = () => {
      delete section.dataset.highlighted
    }
    const timeout = window.setTimeout(clear, 2200)
    return () => {
      window.clearTimeout(timeout)
      clear()
    }
  }, [target])

  if (!sources.length) return null
  return (
    <section aria-labelledby="source-heading" className="mt-9">
      <h3
        id="source-heading"
        tabIndex={-1}
        className="mb-3 scroll-mt-20 text-base font-semibold tracking-tight"
      >
        Source passages{' '}
        <span className="ml-1 text-sm font-normal text-(--muted)">{sources.length}</span>
      </h3>
      <div className="divide-y divide-(--line) border-y border-(--line)">
        {sources.map((source) => {
          const browser = source.method === 'playwright'
          const MethodIcon = browser ? MousePointer2 : Globe
          return (
            <details
              key={source.id}
              id={`source-${source.id}`}
              className="group scroll-mt-20 px-2 transition-colors duration-200 data-[highlighted=true]:bg-(--tint) motion-reduce:transition-none sm:px-3"
            >
              <summary className="flex cursor-pointer items-center gap-2 rounded-sm px-1 py-3 hover:text-(--accent)">
                <span className="shrink-0 text-xs font-semibold whitespace-nowrap text-(--accent) tabular-nums">
                  {source.id}
                </span>
                <span className="min-w-0 flex-1 font-medium">{source.publisher}</span>
                <span className="flex shrink-0 items-center gap-1 text-xs whitespace-nowrap text-(--muted)">
                  <MethodIcon size={14} aria-hidden />
                  {browser ? 'Playwright' : 'HTTP'}
                </span>
                <ChevronDown
                  size={16}
                  aria-hidden
                  className="shrink-0 text-(--muted) group-open:rotate-180"
                />
              </summary>
              <div className="space-y-3 px-1 pb-4">
                <blockquote className="border-l-2 border-(--accent) pl-3 leading-6 whitespace-pre-wrap">
                  {source.passage}
                </blockquote>
                {source.interaction && (
                  <p className="text-[13px] text-(--muted)">{source.interaction}</p>
                )}
                <div className="text-xs text-(--muted)">
                  Retrieved{' '}
                  <time dateTime={source.fetched_at} title={source.fetched_at}>
                    {formatTime(source.fetched_at)}
                  </time>
                  {source.source_group && source.source_group !== source.publisher && (
                    <span> · Source group {source.source_group}</span>
                  )}
                </div>
                {publicLink(source.url) ? (
                  <a
                    href={source.url}
                    className="flex items-start gap-1.5 text-[13px] text-(--accent) underline decoration-current/40 underline-offset-2 hover:decoration-current"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <ExternalLink size={14} className="mt-0.5 shrink-0" aria-hidden />
                    <span className="min-w-0">{source.url}</span>
                  </a>
                ) : (
                  <p className="text-xs text-(--muted)">Source link unavailable</p>
                )}
                {target?.id === source.id && (
                  <button
                    type="button"
                    className="flex min-h-8 items-center gap-1.5 text-[13px] font-medium text-(--accent) hover:underline"
                    onClick={() => {
                      const candidate = target.trigger.closest('details')
                      if (candidate) candidate.open = true
                      target.trigger.focus({ preventScroll: true })
                      scrollToItem(target.trigger, 'center')
                    }}
                  >
                    <ArrowUpLeft size={15} aria-hidden />
                    Back to citation
                  </button>
                )}
              </div>
            </details>
          )
        })}
      </div>
    </section>
  )
}
