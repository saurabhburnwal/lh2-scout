import { useEffect, useState } from 'react'
import { ArrowDownRight, Check, ChevronDown, Copy } from 'lucide-react'
import type { CompanyDetail, Evidence, Opportunity } from '../../types'
import { plural } from '../../lib/format'
import { Citations, openSection, type Cite } from '../evidence/EvidenceExplorer'
import { Confidence, Fit } from '../ui/Decision'
import { EvidenceCoverage } from './EvidenceCoverage'

export function Comparison({ company }: { company: CompanyDetail }) {
  return (
    <section aria-labelledby="comparison-heading" className="my-6">
      <h3 id="comparison-heading" className="mb-2 text-base font-semibold tracking-tight">
        Compare opportunities
      </h3>
      <div className="divide-y divide-(--line) border-y border-(--line)">
        {company.opportunities.map((item, index) => (
          <button
            key={item.dataset}
            type="button"
            data-jump={index}
            aria-controls={`opportunity-${index}`}
            className="grid w-full grid-cols-[auto_1fr_auto] items-center gap-x-3 gap-y-1.5 px-1 py-3 text-left text-[13px] hover:bg-(--tint) sm:grid-cols-[minmax(0,1fr)_8rem_6rem_auto]"
            onClick={() => openSection(`opportunity-${index}`)}
          >
            <span className="col-span-2 min-w-0 font-medium sm:col-span-1">
              {item.dataset}
              {index === company.primary_index && (
                <span className="ml-2 text-xs text-(--accent)">Primary</span>
              )}
              {item.scorecard && (
                <span className="mt-0.5 block text-xs font-normal text-muted">
                  Evidence coverage {item.scorecard.score}/100
                  {item.scorecard.blockers.length > 0 && (
                    <span className="text-critical"> · Restriction cited</span>
                  )}
                </span>
              )}
            </span>
            <span>
              <Fit value={item.fit} />
            </span>
            <span>
              <Confidence value={item.confidence} />
            </span>
            <ArrowDownRight
              size={15}
              aria-hidden
              className="col-start-3 row-span-2 row-start-1 text-(--muted) sm:col-start-4 sm:row-span-1"
            />
          </button>
        ))}
      </div>
    </section>
  )
}

export function FollowUp({ question }: { question: string }) {
  const [feedback, setFeedback] = useState('')
  useEffect(() => {
    if (!feedback) return
    const timer = window.setTimeout(() => setFeedback(''), 2400)
    return () => window.clearTimeout(timer)
  }, [feedback])

  async function copy() {
    try {
      await navigator.clipboard.writeText(question)
      setFeedback('Copied')
    } catch {
      setFeedback('Select the question to copy it manually.')
    }
  }

  return (
    <div className="rounded-lg bg-(--tint) px-4 pt-2 pb-3.5">
      <div className="flex items-center justify-between gap-3 text-(--accent)">
        <h4 className="font-semibold">Ask next</h4>
        <button
          type="button"
          data-copy-question=""
          onClick={copy}
          className="flex min-h-8 items-center gap-1.5 text-xs font-medium hover:underline"
        >
          {feedback === 'Copied' ? <Check size={14} aria-hidden /> : <Copy size={14} aria-hidden />}
          {feedback === 'Copied' ? feedback : 'Copy question'}
        </button>
      </div>
      <p data-field="follow_up" className="leading-[1.6] select-text">
        {question}
      </p>
      <span role="status" className={feedback === 'Copied' ? 'sr-only' : 'text-xs text-(--muted)'}>
        {feedback}
      </span>
    </div>
  )
}

function ReviewNotes({ item }: { item: Opportunity }) {
  if (!item.adjustments?.length && !item.review_flags?.length) return null
  return (
    <div className="space-y-2 border-l-2 border-amber-500 pl-3 text-[13px]">
      {!!item.adjustments?.length && (
        <div>
          <h4 className="font-semibold">Assessment adjustments</h4>
          {item.adjustments.map((value, index) => (
            <p key={index}>{value}</p>
          ))}
          {item.original_fit && item.original_confidence && (
            <p className="mt-1 text-(--muted)">
              Original recommendation · {item.original_fit.toLowerCase()},{' '}
              {item.original_confidence.toLowerCase()} confidence
            </p>
          )}
          {item.original_confidence_reason &&
            item.original_confidence_reason !== item.confidence_reason && (
              <p className="text-(--muted)">{item.original_confidence_reason}</p>
            )}
        </div>
      )}
      {!!item.review_flags?.length && (
        <div>
          <h4 className="font-semibold">Review flags</h4>
          {item.review_flags.map((flag, index) => (
            <p key={index}>{flag}</p>
          ))}
        </div>
      )}
    </div>
  )
}

interface OpportunityProps {
  item: Opportunity
  index: number
  primary: boolean
  sources: Evidence[]
  onCite: Cite
}

export function OpportunitySection({ item, index, primary, sources, onCite }: OpportunityProps) {
  const cited = new Set(item.facts.flatMap((fact) => fact.evidence_ids))
  const groups = new Set(
    sources.filter((source) => cited.has(source.id)).map((source) => source.source_group),
  )
  return (
    <details
      open={primary}
      id={`opportunity-${index}`}
      data-primary={primary}
      className="candidate group scroll-mt-20 rounded-lg border border-(--line) data-[primary=true]:border-[#b3d1c9]"
    >
      <summary className="flex cursor-pointer items-start gap-3 rounded-lg p-4 hover:bg-[#f7faf9] sm:px-5">
        <span className="min-w-0 flex-1">
          <span className="mb-1 block text-xs font-medium text-(--muted)">
            Opportunity {index + 1}
            {primary && <span className="ml-2 text-(--accent)">Primary</span>}
          </span>
          <span
            data-field="dataset"
            className="block text-base leading-snug font-semibold tracking-tight"
          >
            {item.dataset}
          </span>
          <span className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px]">
            <Fit value={item.fit} />
            <span className="flex items-center gap-1">
              <Confidence value={item.confidence} />
              <span className="text-(--muted)">confidence</span>
            </span>
          </span>
        </span>
        <ChevronDown
          size={18}
          aria-hidden
          className="mt-1 shrink-0 text-(--muted) group-open:rotate-180"
        />
      </summary>
      <div className="space-y-5 border-t border-(--line) p-4 leading-[1.6] sm:p-5">
        <div>
          <h4 className="mb-1 font-semibold">What it suggests</h4>
          <p data-field="rationale">{item.rationale}</p>
          <dl className="mt-3 grid gap-x-4 gap-y-1.5 text-[13px] sm:grid-cols-[auto_minmax(0,1fr)]">
            <dt className="text-(--muted)">Workflow</dt>
            <dd data-field="workflow">{item.workflow}</dd>
            <dt className="text-(--muted)">AI task</dt>
            <dd data-field="ai_task">{item.ai_task}</dd>
          </dl>
        </div>
        {item.scorecard && (
          <EvidenceCoverage card={item.scorecard} sources={sources} onCite={onCite} />
        )}
        <FollowUp question={item.follow_up} />
        <div>
          <h4 className="mb-2 flex flex-wrap items-baseline justify-between gap-x-2 font-semibold">
            What we observed
            {groups.size > 0 && (
              <span className="text-xs font-normal text-muted">
                {plural(groups.size, 'source group')} cited
              </span>
            )}
          </h4>
          <ul className="space-y-3">
            {item.facts.map((fact, i) => (
              <li className="fact" key={i}>
                <span data-field="claim">{fact.claim}</span>
                <Citations ids={fact.evidence_ids} sources={sources} onCite={onCite} />
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h4 className="mb-1 font-semibold">Confidence assessment</h4>
          <p data-field="confidence_reason">{item.confidence_reason}</p>
        </div>
        <ReviewNotes item={item} />
        <div>
          <h4 className="mb-1 font-semibold">What could change our mind</h4>
          <p data-field="limitation">{item.limitation}</p>
        </div>
      </div>
    </details>
  )
}
