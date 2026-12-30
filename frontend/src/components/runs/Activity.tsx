import { CheckCircle2, CircleAlert, Clock3, ExternalLink, Timer } from 'lucide-react'
import { active } from '../../hooks/useWorkspace'
import { formatTime, label } from '../../lib/format'
import type { Run } from '../../types'

export function RunLink({ run }: { run: Run }) {
  return run.url && /^https:\/\/github\.com\//i.test(run.url) ? (
    <a
      className="inline-flex items-center gap-1 text-accent hover:underline"
      href={run.url}
      target="_blank"
      rel="noopener noreferrer"
    >
      #{run.id}
      <ExternalLink size={12} aria-hidden />
    </a>
  ) : (
    <span>#{run.id}</span>
  )
}

export function RunState({ run }: { run: Run }) {
  const issues = run.status === 'complete' && Boolean(run.failed || run.deferred)
  const Icon =
    run.status === 'failed' || issues ? CircleAlert : run.status === 'complete' ? CheckCircle2 : Timer
  return (
    <span className={'run-state ' + (issues ? 'failed normal-case' : run.status)}>
      <Icon size={16} aria-hidden />
      {issues ? 'Completed with issues' : label(run.status)}
    </span>
  )
}

export function Activity({
  run,
  scheduled,
  cleanScheduled,
  timer,
}: {
  run?: Run
  scheduled?: Run | null
  cleanScheduled?: Run | null
  timer?: Run
}) {
  const last = cleanScheduled === undefined ? scheduled : cleanScheduled
  if (!run)
    return (
      <section className="automation" aria-label="Automation activity">
        <Clock3 className="text-muted" size={17} aria-hidden />
        <span className="font-medium">No workflow runs recorded</span>
        <span className="text-muted">Waiting for an automatic or manual scan.</span>
      </section>
    )
  return (
    <section className="automation" aria-label="Automation activity" aria-live="polite">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-medium">
          {run.trigger === 'schedule' ? 'GitHub schedule' : label(run.source ?? run.trigger) + ' run'}
        </span>
        <RunLink run={run} />
        <RunState run={run} />
        <span className="text-muted">
          {active(run) || run.status === 'failed'
            ? (run.stage ?? label(run.status))
            : formatTime(run.ended_at, true)}
        </span>
      </div>
      {run.synced != null && (
        <span className="activity-counts">
          {run.new_rows != null && (
            <span>
              <b>{run.new_rows}</b> researched
            </span>
          )}
          <span>
            <b>{run.synced}</b> Sheet {run.synced === 1 ? 'row' : 'rows'} synced
          </span>
          <span>
            <b>{run.skipped}</b> skipped
          </span>
          {!!run.deferred && (
            <span>
              <b>{run.deferred}</b> deferred
            </span>
          )}
          <span className={run.failed ? 'text-critical' : ''}>
            <b>{run.failed}</b> failed
          </span>
        </span>
      )}
      {run.error && run.error !== run.stage && <span className="text-critical">{run.error}</span>}
      {last && last.id !== run.id ? (
        <span className="text-muted sm:ml-auto">
          {cleanScheduled !== undefined ? 'Last clean GitHub schedule' : 'Last completed GitHub schedule'}
          {' · ' + formatTime(last.ended_at, true)}
        </span>
      ) : timer && timer.id !== run.id ? (
        <span className="text-muted inline-flex flex-wrap items-center gap-1.5 sm:ml-auto">
          External timer · {formatTime(timer.ended_at ?? timer.started_at, true)}
          <RunState run={timer} />
        </span>
      ) : null}
    </section>
  )
}
