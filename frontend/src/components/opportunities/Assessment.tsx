import { ArrowDown } from 'lucide-react'
import { useState } from 'react'
import type { CompanyDetail } from '../../types'
import { formatTime, plural } from '../../lib/format'
import {
  Citations,
  EvidenceExplorer,
  type CitationTarget,
  type Cite,
} from '../evidence/EvidenceExplorer'
import { Confidence, Fit } from '../ui/Decision'
import { Comparison, FollowUp, OpportunitySection } from './OpportunitySections'

function AssessmentHeader({ company }: { company: CompanyDetail }) {
  const { model, opportunity_count: count } = company
  const primary =
    company.primary_index === null ? undefined : company.opportunities[company.primary_index]
  const identity = [company.domain, company.country].filter(Boolean).join(' · ')
  return (
    <header className="mb-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-50">
          <h2 className="text-[25px] leading-tight font-semibold tracking-tight">
            {company.company}
          </h2>
          {identity && <p className="mt-1 text-sm text-(--muted)">{identity}</p>}
        </div>
        {primary && (
          <div className="flex items-center gap-2 text-[13px]">
            <span className="text-(--muted)">Primary fit</span>
            <Fit value={primary.fit} />
          </div>
        )}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-(--muted)">
        <span className="font-medium text-(--ink)">
          {plural(count, 'opportunity', 'opportunities')}
        </span>
        <span aria-hidden>·</span>
        <span>{model ? plural(model.requests, 'model request') : 'No model request'}</span>
        {model && <span className="text-xs">({model.model})</span>}
        {primary && (
          <button
            type="button"
            className="text-accent hover:underline"
            onClick={() => {
              const detail = document.getElementById('opportunity-' + company.primary_index)
              if (detail instanceof HTMLDetailsElement) {
                detail.open = true
                const question = detail.querySelector<HTMLButtonElement>(
                  'button[data-copy-question]',
                )
                question?.focus({ preventScroll: true })
                question?.scrollIntoView({ block: 'center' })
              }
            }}
          >
            Ask next <ArrowDown size={12} className="inline" aria-hidden />
          </button>
        )}
        {company.evidence.length > 0 && (
          <button
            type="button"
            className="text-accent hover:underline"
            onClick={() => {
              const heading = document.getElementById('source-heading')
              heading?.focus({ preventScroll: true })
              heading?.scrollIntoView({ block: 'start' })
            }}
          >
            {plural(company.evidence.length, 'source passage')}{' '}
            <ArrowDown size={12} className="inline" aria-hidden />
          </button>
        )}
      </div>
      <p className="mt-1 text-[13px] text-(--muted)">
        Updated{' '}
        <time dateTime={company.updated_at} title={company.updated_at}>
          {formatTime(company.updated_at)}
        </time>
      </p>
    </header>
  )
}

const statusNotes: Record<string, string> = {
  NEEDS_IDENTITY: 'Add the official domain in the Sheet to identify the company.',
  COLLECTION_INCOMPLETE: 'A usable set of public sources could not be collected.',
  INVALID_OUTPUT:
    'The model response failed validation. Review the cited material before pursuing a partnership.',
  PROVIDER_ERROR:
    'The provider returned an error. No recommendation was saved. This request will not retry automatically.',
  UNCERTAIN: 'The outcome of the model request is unknown. A manual check is needed.',
  DEFERRED: 'Waiting for the provider cooldown to end.',
  PRE_DISPATCH: 'The worker stopped before sending a request.',
  EVALUATING: 'The company is being evaluated. Check run history for progress.',
}

function NoOpportunity({ company, onCite }: { company: CompanyDetail; onCite: Cite }) {
  const { primary, abstention, status, reason } = company
  const explanation = abstention?.reason || primary.why || reason
  const question = abstention?.follow_up || primary.follow_up
  const message =
    status === 'INVALID_OUTPUT' && reason.includes('evidence.browser')
      ? 'The response lacked a citation from a browser interaction. It was rejected before a decision could be saved.'
      : statusNotes[status]
  return (
    <section className="space-y-4 border-t border-(--line) pt-5">
      <div className="flex flex-wrap items-center gap-3">
        <Fit value={primary.fit || status} />
        {primary.confidence && (
          <span className="flex items-center gap-1 text-[13px]">
            <Confidence value={primary.confidence} />
            <span className="text-(--muted)">confidence</span>
          </span>
        )}
      </div>
      <div className="space-y-2 leading-[1.6]">
        {message && (!company.next_action || status === 'INVALID_OUTPUT') && <p>{message}</p>}
        {abstention && <p className="font-medium">Grounded abstention</p>}
        {status === 'INVALID_OUTPUT' && !company.next_action && (
          <p>Review the source passages manually. Another scan will reuse this outcome.</p>
        )}
        {explanation && status === 'INVALID_OUTPUT' && (
          <details className="text-[13px] text-muted">
            <summary className="font-medium underline underline-offset-2">
              Validation details
            </summary>
            <p data-field="reason" className="mt-2">
              {explanation}
            </p>
          </details>
        )}
        {explanation && status !== 'INVALID_OUTPUT' && (
          <p data-field="reason" className={message ? 'text-[13px] text-(--muted)' : undefined}>
            {explanation}
          </p>
        )}
        <Citations
          ids={abstention?.evidence_ids ?? primary.evidence_ids}
          sources={company.evidence}
          onCite={onCite}
        />
      </div>
      {company.scope !== 'historical' && company.next_action && (
        <div className="space-y-1 text-sm">
          <p><strong>Next step</strong> · {company.next_action}</p>
          {company.next_eligible && (
            <p>Next eligible · <time dateTime={company.next_eligible}>{formatTime(company.next_eligible)}</time></p>
          )}
        </div>
      )}
      {company.category === 'collection' && company.collection?.stage && (
        <p className="text-sm text-muted">
          Collection · {company.collection.stage} · {company.collection.searches} searches · {company.collection.visits} visits
          {' '}including {company.collection.browser_visits} browser documents
        </p>
      )}
      {question && <FollowUp question={question} />}
    </section>
  )
}

export function Assessment({ company }: { company: CompanyDetail }) {
  const [target, setTarget] = useState<CitationTarget | null>(null)
  return (
    <article
      id="report"
      className="px-4 pt-5 pb-12 text-sm text-(--ink) [overflow-wrap:anywhere] sm:px-7 sm:pt-7"
    >
      <AssessmentHeader company={company} />
      {company.scope === 'historical' && (
        <p className="mb-4 font-medium text-muted">Historical assessment · outside the current Sheet snapshot</p>
      )}
      {!!company.prose_review?.length && (
        <p className="mb-4 font-medium text-critical">
          Wording needs review for {company.prose_review.map(i => company.opportunities[i]?.dataset).join(', ')}.
          Compare the original rationale with the cited passages.
        </p>
      )}
      {company.opportunities.length > 1 && <Comparison company={company} />}
      {company.opportunities.length ? (
        <div className="space-y-3">
          {company.opportunities.map((item, index) => (
            <OpportunitySection
              key={`${company.id}:${item.dataset}`}
              primary={index === company.primary_index}
              item={item}
              index={index}
              sources={company.evidence}
              onCite={setTarget}
            />
          ))}
        </div>
      ) : (
        <NoOpportunity company={company} onCite={setTarget} />
      )}
      <EvidenceExplorer sources={company.evidence} target={target} />
    </article>
  )
}
