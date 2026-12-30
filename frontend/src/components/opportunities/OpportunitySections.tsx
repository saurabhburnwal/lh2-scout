import { useEffect, useState } from 'react'
import { Check, ChevronDown, Copy } from 'lucide-react'
import type { CompanyDetail, Evidence, Fact, Opportunity } from '../../types'
import { Citations, Passage, type Cite } from '../evidence/EvidenceExplorer'
import { Confidence, Fit } from '../ui/Decision'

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
    <div className="follow-up">
      <div className="flex items-center justify-between gap-3">
        <h4 className="text-lg font-bold">Ask next</h4>
        <button
          type="button"
          data-copy-question=""
          onClick={copy}
          className="flex min-h-9 items-center gap-1.5 text-sm font-medium hover:text-accent"
          aria-label={feedback === 'Copied' ? feedback : 'Copy question'}
          title="Copy question"
        >
          {feedback === 'Copied' ? <Check size={14} aria-hidden /> : <Copy size={20} aria-hidden />}
          {feedback === 'Copied' && feedback}
        </button>
      </div>
      <p data-field="follow_up" className="leading-snug select-text">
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

function SupportedFact({
  fact,
  sources,
  onCite,
}: {
  fact: Fact
  sources: Evidence[]
  onCite: Cite
}) {
  return (
    <div className="fact">
      <span data-field="claim">{fact.claim}</span>{' '}
      <Citations ids={fact.evidence_ids} sources={sources} onCite={onCite} />
    </div>
  )
}

interface Props {
  company: CompanyDetail
  onCite: Cite
}

export function Opportunities({ company, onCite }: Props) {
  const { opportunities, primary_index, evidence } = company
  const [current, setCurrent] = useState(primary_index)
  const multiple = opportunities.length > 1
  return (
    <section
      aria-label={multiple ? 'Compare opportunities' : 'Opportunity'}
      className={multiple ? 'comparison' : 'single'}
    >
      {opportunities.map((item, index) => {
        const primary = index === primary_index
        const source = evidence.find((e) => e.id === item.facts[0]?.evidence_ids[0])
        const confidence = (
          <span className="inline-flex items-center gap-1 text-accent">
            <Confidence value={item.confidence} /> confidence
          </span>
        )
        return (
          <details
            key={index}
            open={primary}
            id={'opportunity-' + index}
            data-primary={primary}
            data-current={index === current}
            className="candidate"
            onToggle={(event) => {
              if (event.currentTarget.open) setCurrent(index)
            }}
          >
            <summary data-jump={index}>
              {multiple && (
                <span className="tabular-nums">{String(index + 1).padStart(2, '0')}</span>
              )}
              <span data-field="dataset">{item.dataset}</span>
              <Fit value={item.fit} />
              {!multiple && confidence}
              {!multiple && <ChevronDown size={18} aria-hidden />}
            </summary>
            <div className="opportunity-body">
              {multiple && (
                <header>
                  <p className="mb-1 text-sm font-bold tracking-wide text-accent uppercase">
                    {primary ? 'Primary opportunity' : 'Opportunity ' + (index + 1)}
                  </p>
                  <h4>{item.dataset}</h4>
                  {confidence}
                </header>
              )}
              {item.facts[0] && (
                <SupportedFact fact={item.facts[0]} sources={evidence} onCite={onCite} />
              )}
              {source && <Passage source={source} />}
              <div>
                <h4 className="mr-3 inline font-bold">Limitation</h4>
                <span data-field="limitation">{item.limitation}</span>
              </div>
              <FollowUp question={item.follow_up} />
              <ReviewNotes item={item} />
              {item.facts.length > 1 && (
                <section className="space-y-3 border-t border-line pt-4">
                  <h4 className="font-semibold">Additional observations</h4>
                  {item.facts.slice(1).map((fact, i) => (
                    <SupportedFact key={i} fact={fact} sources={evidence} onCite={onCite} />
                  ))}
                </section>
              )}
              <div className="border-t border-line pt-4">
                <h4 className="mb-1 font-semibold">What it suggests</h4>
                <p data-field="rationale">{item.rationale}</p>
                <dl className="mt-3 grid gap-x-4 gap-y-1.5 text-[15px] sm:grid-cols-[auto_minmax(0,1fr)]">
                  <dt className="text-muted">Workflow</dt>
                  <dd data-field="workflow">{item.workflow}</dd>
                  <dt className="text-muted">AI task</dt>
                  <dd data-field="ai_task">{item.ai_task}</dd>
                </dl>
              </div>
              <div>
                <h4 className="mb-1 font-semibold">Confidence assessment</h4>
                <p data-field="confidence_reason">{item.confidence_reason}</p>
              </div>
            </div>
          </details>
        )
      })}
    </section>
  )
}
