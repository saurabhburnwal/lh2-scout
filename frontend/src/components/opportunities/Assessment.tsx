import { ArrowUpRight } from 'lucide-react'
import { useState } from 'react'
import type { CompanyDetail } from '../../types'
import { formatTime, plural } from '../../lib/format'
import {
  Citations,
  EvidenceExplorer,
  type CitationTarget,
  type Cite,
} from '../evidence/EvidenceExplorer'
import { Confidence, Fit, Monogram } from '../ui/Decision'
import { FollowUp, Opportunities } from './OpportunitySections'

function AssessmentHeader({ company }: { company: CompanyDetail }) {
  const { model, opportunity_count: count } = company
  const domain = company.domain
  const website = /^[a-z0-9.-]+$/i.test(domain) && domain.includes('.') ? 'https://' + domain : null
  return (
    <header>
      <div className="assessment-identity">
        <Monogram name={company.company} />
        <div className="min-w-0">
          <h2 aria-live="polite">{company.company}</h2>
          <div className="flex flex-wrap items-center gap-x-3 text-muted">
            {website ? (
              <a
                className="inline-flex items-center gap-1 hover:underline"
                href={website}
                rel="noopener noreferrer"
                target="_blank"
              >
                {domain} <ArrowUpRight size={16} aria-hidden />
              </a>
            ) : (
              domain
            )}
            {domain && company.country && <span aria-hidden>·</span>}
            {company.country}
          </div>
        </div>
      </div>
      <div className="assessment-counts">
        <h3>{plural(count, 'opportunity', 'opportunities')}</h3>
        <span title={model?.model}>
          {model ? plural(model.requests, 'model request') : 'No model request'}
        </span>
      </div>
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
        {message && <p>{message}</p>}
        {status === 'INVALID_OUTPUT' && (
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
      {question && <FollowUp question={question} />}
    </section>
  )
}

export function Assessment({ company }: { company: CompanyDetail }) {
  const [target, setTarget] = useState<CitationTarget | null>(null)
  return (
    <article id="report">
      <AssessmentHeader company={company} />
      {company.opportunities.length ? (
        <Opportunities company={company} onCite={setTarget} />
      ) : (
        <NoOpportunity company={company} onCite={setTarget} />
      )}
      <p className="mt-6 flex flex-wrap gap-x-3 gap-y-1 text-sm text-muted">
        <span>
          Updated{' '}
          <time dateTime={company.updated_at} title={company.updated_at}>
            {formatTime(company.updated_at)}
          </time>
        </span>
        {company.model && <span>Model · {company.model.model}</span>}
      </p>
      <EvidenceExplorer sources={company.evidence} target={target} />
    </article>
  )
}
