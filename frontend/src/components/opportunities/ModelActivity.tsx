import { ChevronDown } from 'lucide-react'
import { formatTime, label } from '../../lib/format'
import type { CompanyDetail } from '../../types'

type Model = NonNullable<CompanyDetail['model']>

function AttemptHistory({ attempts }: { attempts: Model['attempts'] }) {
  if (!attempts?.length || (attempts.length === 1 && attempts[0]?.state === 'VALIDATED'))
    return null
  return (
    <details className="group mt-2 text-xs" data-field="attempt_history">
      <summary className="flex flex-wrap items-center gap-x-2 gap-y-1 py-1 text-accent">
        <span className="inline-flex items-center gap-1 font-medium">
          Attempt history
          <ChevronDown size={14} className="group-open:rotate-180" aria-hidden />
        </span>
        {attempts.map((attempt) => (
          <span key={attempt.attempt_no} className="text-muted">
            {attempt.http_status == null ? label(attempt.state) : 'HTTP ' + attempt.http_status}
          </span>
        ))}
      </summary>
      <ol className="mt-1 divide-y divide-line border-y border-line">
        {attempts.map((attempt) => (
          <li
            key={attempt.attempt_no}
            className="flex flex-wrap items-baseline gap-x-2 gap-y-1 py-2"
          >
            <span className="font-medium">Attempt {attempt.attempt_no}</span>
            <span>
              {label(attempt.state)}
              {attempt.http_status != null && ' · HTTP ' + attempt.http_status}
              {attempt.error_kind && ' · ' + label(attempt.error_kind)}
            </span>
            {attempt.dispatched_at && (
              <time className="w-full text-muted sm:ml-auto sm:w-auto" dateTime={attempt.dispatched_at}>
                {formatTime(attempt.dispatched_at, 'seconds')}
              </time>
            )}
          </li>
        ))}
      </ol>
    </details>
  )
}

function Counter({ field, value, unit }: { field: string; value?: number | null; unit: string }) {
  if (value == null) return null
  return (
    <span>
      <b className="font-medium text-ink" data-field={field}>{value}</b>
      {' ' + unit + (value === 1 ? '' : 's')}
    </span>
  )
}

export function ModelActivity({ model }: { model: Model }) {
  return (
    <>
      <p className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-muted">
        <Counter field="http_attempts" value={model.requests} unit="HTTP attempt" />
        <Counter
          field="successful_generations"
          value={model.successful_generations}
          unit="successful generation"
        />
        <Counter
          field="validated_assessments"
          value={model.validated_assessments}
          unit="validated assessment"
        />
      </p>
      <AttemptHistory attempts={model.attempts} />
    </>
  )
}

export function NextAction({ company }: { company: CompanyDetail }) {
  const { status, model, next_action: action } = company
  if (company.scope === 'historical') return null

  const isProvider = status === 'PROVIDER_ERROR' || status === 'DEFERRED'
  const eligible = company.next_eligible ?? (isProvider ? model?.next_retry : null)
  const retry = isProvider && !!model?.requests && (
    model.retry_eligible === false
      ? 'No automatic retry'
      : model.retry_eligible || eligible
        ? 'Retry pending'
        : null
  )
  if (!action && !eligible && !retry) return null
  return (
    <div className="space-y-1 text-sm">
      <p>
        {retry ? <strong data-field="retry_status">{retry}</strong> : <strong>Next step</strong>}
        {action && ' · ' + action}
      </p>
      {eligible && (
        <p>
          Next eligible ·{' '}
          <time dateTime={eligible} data-field="next_eligible" title={eligible}>
            {formatTime(eligible, 'seconds')}
          </time>
        </p>
      )}
    </div>
  )
}
