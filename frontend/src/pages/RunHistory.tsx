import { ArrowDown, ArrowUp, ChevronDown, ListFilter } from 'lucide-react'
import { useState } from 'react'
import { formatTime, label } from '../lib/format'
import type { Run, Workspace } from '../types'
import { RunLink, RunState } from '../components/runs/Activity'

const fields = {
  new_rows: 'New',
  synced: 'Synced',
  skipped: 'Skipped',
  failed: 'Failed',
  model_calls: 'HTTP attempts',
  opportunities: 'Opportunities',
  successful_generations: 'Generated',
  validated_assessments: 'Validated',
} as const
const allKeys = Object.keys(fields) as (keyof typeof fields)[]

function Latest({ title, run }: { title: string; run?: Run | null }) {
  return (
    <div className="min-w-0">
      <h2 className="mb-2 text-[13px] font-medium text-muted">{title}</h2>
      {run ? (
        <>
          <div className="mb-1 flex flex-wrap items-center gap-2">
            <RunState run={run} /> <RunLink run={run} />
          </div>
          <span className="text-[13px] text-muted">
            {formatTime(run.ended_at || run.started_at)}
          </span>
        </>
      ) : (
        <span className="text-sm">No run recorded</span>
      )}
    </div>
  )
}

export function RunHistory({ data, current }: { data: Workspace; current?: Run }) {
  const [filter, setFilter] = useState('')
  const [status, setStatus] = useState('')
  const [ascending, setAscending] = useState(false)
  const latest = (trigger: string) =>
    (current?.source ?? current?.trigger) === trigger
      ? current
      : data.runs.find((r) => (r.source ?? r.trigger) === trigger)
  const history = current
    ? [current, ...data.history.filter((r) => r.id !== current.id)]
    : data.history
  const showModelResults = history.some(
    (run) => run.successful_generations != null || run.validated_assessments != null,
  )
  const keys = showModelResults
    ? allKeys
    : allKeys.filter((k) => k !== 'successful_generations' && k !== 'validated_assessments')
  const rows = history.filter(
    (run) => (!filter || (run.source ?? run.trigger) === filter) && (!status || run.status === status),
  )
  if (ascending) rows.reverse()
  const Arrow = ascending ? ArrowUp : ArrowDown
  return (
    <>
      <div className="space-y-1 text-sm text-muted">
        <p>
          {data.schedule
            ? 'GitHub schedule · ' + data.schedule + '. '
            : 'Scheduled runs use the GitHub schedule. '}
          External timer runs come from cron-job.org.
        </p>
        {data.last_completed !== undefined && (
          <p>
            Last completed scan ·{' '}
            {data.last_completed ? (
              <>
                {label(data.last_completed.source ?? data.last_completed.trigger)} · {formatTime(data.last_completed.ended_at)} ·{' '}
                <RunState run={data.last_completed} />
              </>
            ) : (
              'None recorded'
            )}
          </p>
        )}
      </div>
      <section className="automation latest items-start" aria-label="Automation activity">
        <Latest title="Latest external timer run" run={latest('cron-job.org')} />
        <Latest title="Latest manual run" run={latest('workflow_dispatch')} />
        <Latest title="Latest scheduled run" run={latest('schedule')} />
        {data.last_clean_schedule === undefined ? (
          <Latest title="Last successful schedule" run={data.last_schedule} />
        ) : (
          <Latest title="Last clean scheduled scan" run={data.last_clean_schedule} />
        )}
      </section>
      <section className="surface">
        <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-4">
          <h2 className="section-heading">Recent runs</h2>
          <span className="fine">
            Local time · {Intl.DateTimeFormat().resolvedOptions().timeZone}
          </span>
        </div>
        {(data.schedule || showModelResults) && (
          <p className="fine px-5 pb-3">
            {data.schedule && 'Synced counts Sheet writes, including error statuses. Skipped rows keep their previous result. '}
            {showModelResults &&
              'HTTP attempts include failed requests. Generated counts successful responses. Validated counts assessments that passed the checks.'}
          </p>
        )}
        {history.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-5 pb-3">
            <div role="group" aria-label="Trigger" className="flex flex-wrap items-center gap-x-4">
              {['', 'cron-job.org', 'schedule', 'workflow_dispatch'].map((value) => (
                <button
                  type="button"
                  key={value}
                  className="min-h-9 text-[13px] font-medium text-muted hover:text-accent aria-pressed:text-accent aria-pressed:underline aria-pressed:decoration-2 aria-pressed:underline-offset-8"
                  aria-pressed={filter === value}
                  onClick={() => setFilter(value)}
                >
                  {value ? label(value) : 'All runs'}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-4">
              <label className="select">
                <ListFilter size={15} aria-hidden />
                <select aria-label="Run status" value={status} onChange={(e) => setStatus(e.target.value)}>
                  <option value="">All statuses</option>
                  {['queued', 'running', 'complete', 'failed'].map((value) => (
                    <option key={value} value={value}>{label(value)}</option>
                  ))}
                </select>
                <ChevronDown size={14} aria-hidden />
              </label>
              <button
                className="inline-flex min-h-9 items-center gap-1 text-[13px] text-muted hover:text-accent"
                aria-label={ascending ? 'Started, sort newest first' : 'Started, sort oldest first'}
                onClick={() => setAscending(!ascending)}
              >
                Started <Arrow size={14} aria-hidden />
              </button>
            </div>
          </div>
        )}
        <table className="records runs" aria-label="Recent scans">
          <thead>
            <tr>
              <th>Workflow</th>
              <th>Status</th>
              <th aria-sort={ascending ? 'ascending' : 'descending'}>Time</th>
              {keys.map((key) => (
                <th key={key}>{fields[key]}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((run) => (
              <tr key={run.id}>
                <td>
                  <div className="font-medium">{label(run.source ?? run.trigger)}</div>
                  <RunLink run={run} />
                </td>
                <td>
                  <RunState run={run} />
                  {!!run.deferred && <div className="fine mt-1">{run.deferred} deferred</div>}
                  {run.stage && run.stage !== 'Completed with issues' && (
                    <div className="fine mt-1">{run.stage}</div>
                  )}
                  {run.error && run.error !== run.stage && (
                    <span className="text-xs text-critical">{run.error}</span>
                  )}
                </td>
                <td className="run-times">
                  {run.started_at ? (
                    <span>
                      Start ·{' '}
                      <time dateTime={run.started_at} title={run.started_at}>
                        {formatTime(run.started_at, 'seconds')}
                      </time>
                    </span>
                  ) : (
                    <span>Awaiting start time</span>
                  )}
                  {run.ended_at && (
                    <span>
                      End ·{' '}
                      <time dateTime={run.ended_at} title={run.ended_at}>
                        {formatTime(run.ended_at, 'seconds')}
                      </time>
                    </span>
                  )}
                </td>
                {keys.map((key) => (
                  <td key={key} className={key === 'failed' && run.failed ? 'text-critical' : ''}>
                    <span className="mobile-key">{fields[key]}</span>
                    <span data-field={key === 'model_calls' ? 'http_attempts' : key}>
                      {run[key] ?? '—'}
                    </span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {history.length > 0 && !rows.length && (
          <div role="status" className="px-6 py-10 text-center">
            <h3 className="font-medium">No matching runs</h3>
            <button
              className="mt-2 text-accent hover:underline"
              onClick={() => {
                setFilter('')
                setStatus('')
              }}
            >
              Clear filters
            </button>
          </div>
        )}
        {!history.length && (
          <p className="px-6 py-12 text-center text-muted">No completed scans yet.</p>
        )}
      </section>
    </>
  )
}
