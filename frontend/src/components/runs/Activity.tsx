import { ArrowUpRight, Check, Clock3, Timer, X } from 'lucide-react'
import type { ReactNode } from 'react'
import { active } from '../../hooks/useWorkspace'
import { formatTime, label, plural, relativeTime } from '../../lib/format'
import type { Run } from '../../types'

export function RunLink({ run, children }: { run: Run; children?: ReactNode }) {
  const content = children ?? '#' + run.id
  return run.url && /^https:\/\/github\.com\//i.test(run.url) ? (
    <a
      className={children ? 'hover:underline' : 'run-link'}
      href={run.url}
      title={'GitHub Actions run #' + run.id}
      target="_blank"
      rel="noopener noreferrer"
    >
      {content}
      {!children && <ArrowUpRight size={16} aria-hidden />}
    </a>
  ) : (
    <span>{content}</span>
  )
}

function StateIcon({ run }: { run: Run }) {
  const Icon = run.status === 'failed' ? X : run.status === 'complete' ? Check : Timer
  return <Icon className={'state-icon ' + run.status} size={20} aria-hidden />
}

export function RunState({ run }: { run: Run }) {
  return (
    <span className={'run-state ' + run.status}>
      <StateIcon run={run} />
      {label(run.status)}
    </span>
  )
}

export function Activity({
  run,
  asOf,
  scheduleOnly = false,
}: {
  run?: Run | null
  asOf: number
  scheduleOnly?: boolean
}) {
  return (
    <section className="automation" aria-label="Automation activity" aria-live="polite">
      {!run ? (
        <>
          <Clock3 size={20} className="text-muted" aria-hidden />
          {scheduleOnly
            ? 'No successful schedule yet'
            : 'Waiting for the first scheduled or manual scan.'}
        </>
      ) : (
        <>
          <StateIcon run={run} />
          {scheduleOnly ? (
            <h2 aria-label="Last successful schedule">Last successful scheduled run</h2>
          ) : (
            <span>
              {label(run.trigger)} run{' '}
              <span className="lowercase">
                {run.status === 'complete' ? 'Completed' : label(run.status)}
              </span>
            </span>
          )}
          <RunLink run={run}>
            {run.ended_at ? (
              <time title={formatTime(run.ended_at)} dateTime={run.ended_at}>
                {relativeTime(run.ended_at, asOf)}
              </time>
            ) : (
              '#' + run.id
            )}
          </RunLink>
          {(active(run) || run.status === 'failed') && run.stage && <span>· {run.stage}</span>}
          {run.synced != null && (
            <span className="synced">{plural(run.synced, 'company', 'companies')} synced</span>
          )}
          {!!run.failed && <span className="text-critical">· {run.failed} failed</span>}
          {run.error && run.error !== run.stage && (
            <span className="text-critical">{run.error}</span>
          )}
        </>
      )}
    </section>
  )
}
