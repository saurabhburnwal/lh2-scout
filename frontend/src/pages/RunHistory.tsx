import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  Clock3,
  History,
  MousePointer2,
  SlidersHorizontal,
} from 'lucide-react'
import { useState } from 'react'
import { formatTime, label, plural } from '../lib/format'
import type { Run, Workspace } from '../types'
import { Activity, RunLink, RunState } from '../components/runs/Activity'

const fields = {
  new_rows: 'New',
  synced: 'Synced',
  skipped: 'Skipped',
  failed: 'Failed',
  model_calls: 'Requests',
  opportunities: 'Opportunities',
} as const
const keys = Object.keys(fields) as (keyof typeof fields)[]
const clock = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit' })
const started = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
})
const ended = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
  second: '2-digit',
})
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone

function TriggerIcon({ trigger }: { trigger: string }) {
  const Icon = trigger === 'schedule' ? Clock3 : MousePointer2
  return <Icon size={20} aria-hidden />
}

function Latest({ trigger, run }: { trigger: string; run?: Run }) {
  return (
    <div>
      <TriggerIcon trigger={trigger} />
      <h2>
        Latest {label(trigger).toLowerCase()}
        <span className="sr-only"> run</span>
      </h2>
      {run ? (
        <>
          <RunLink run={run} />
          {run.started_at && (
            <time dateTime={run.started_at} title={formatTime(run.started_at)}>
              {clock.format(new Date(run.started_at))}
            </time>
          )}
          <RunState run={run} />
        </>
      ) : (
        <span className="text-muted">No run recorded</span>
      )}
    </div>
  )
}

function RunRow({ run }: { run: Run }) {
  return (
    <tr>
      <td>
        <div className="run-trigger">
          <RunLink run={run} />
          <span className="inline-flex items-center gap-2">
            <TriggerIcon trigger={run.trigger} /> {label(run.trigger)}
          </span>
        </div>
      </td>
      <td className="run-times">
        {run.started_at ? (
          <time dateTime={run.started_at} title={run.started_at}>
            <span className="mobile-key">Start · </span>
            {started.format(new Date(run.started_at))}
          </time>
        ) : (
          'Awaiting start time'
        )}
        {run.ended_at && (
          <time className="fine block" dateTime={run.ended_at} title={run.ended_at}>
            End · {ended.format(new Date(run.ended_at))}
          </time>
        )}
      </td>
      <td className="run-status">
        <RunState run={run} />
        {run.stage && <div className="fine">{run.stage}</div>}
        {run.error && run.error !== run.stage && (
          <span className="text-sm text-critical">{run.error}</span>
        )}
      </td>
      {keys.map((key) => (
        <td key={key} className={key === 'failed' && run.failed ? 'text-critical' : ''}>
          <span className="mobile-key">{fields[key]}</span>
          {run[key] ?? '—'}
        </td>
      ))}
    </tr>
  )
}

export function RunHistory({
  data,
  current,
  asOf,
}: {
  data: Workspace
  current?: Run
  asOf: number
}) {
  const [trigger, setTrigger] = useState('')
  const [status, setStatus] = useState('')
  const [ascending, setAscending] = useState(false)
  const latest = (type: string) =>
    current?.trigger === type ? current : data.runs.find((r) => r.trigger === type)
  const history = current
    ? [current, ...data.history.filter((r) => r.id !== current.id)]
    : data.history
  if (!history.length) {
    return (
      <section className="empty" role="status">
        <History aria-hidden />
        <h2>No completed scans yet.</h2>
        <p>Scheduled and manual GitHub Actions runs appear here. Choose Run now to start a scan.</p>
      </section>
    )
  }
  const filtered = history.filter(
    (r) => (!trigger || trigger === r.trigger) && (!status || status === r.status),
  )
  // The API returns newest first, including a queued run with no start time.
  if (ascending) filtered.reverse()
  const Arrow = ascending ? ArrowUp : ArrowDown
  return (
    <>
      <Activity run={data.last_schedule} asOf={asOf} scheduleOnly />
      <section className="latest" aria-label="Latest runs">
        <Latest trigger="schedule" run={latest('schedule')} />
        <Latest trigger="workflow_dispatch" run={latest('workflow_dispatch')} />
      </section>
      <section aria-label="Run history">
        <div className="run-filters">
          <div className="fit-tabs" role="group" aria-label="Trigger">
            {['', 'schedule', 'workflow_dispatch'].map((value) => (
              <button
                key={value}
                aria-pressed={trigger === value}
                onClick={() => setTrigger(value)}
              >
                {value ? label(value) : 'All runs'}
              </button>
            ))}
          </div>
          <label className="select">
            <SlidersHorizontal size={20} aria-hidden />
            <select
              aria-label="Run status"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">All statuses</option>
              {['queued', 'running', 'complete', 'failed'].map((value) => (
                <option key={value} value={value}>
                  {label(value)}
                </option>
              ))}
            </select>
            <ChevronDown size={18} aria-hidden />
          </label>
        </div>
        {filtered.length ? (
          <>
            <table className="records runs" aria-label="Recent scans">
              <thead>
                <tr>
                  <th scope="col">
                    <div className="run-trigger">
                      <span>Run</span>
                      <span>Trigger</span>
                    </div>
                  </th>
                  <th scope="col" aria-sort={ascending ? 'ascending' : 'descending'}>
                    <button onClick={() => setAscending(!ascending)}>
                      Started <Arrow size={16} aria-hidden />
                    </button>
                  </th>
                  <th scope="col">Status</th>
                  {keys.map((key) => (
                    <th scope="col" key={key}>
                      {fields[key]}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {filtered.map((run) => (
                  <RunRow key={run.id} run={run} />
                ))}
              </tbody>
            </table>
            <p className="totals" role="status">
              {plural(filtered.length, 'run')} <span aria-hidden>·</span> Times shown in {zone}
            </p>
          </>
        ) : (
          <div className="empty" role="status">
            <h3>No matching runs</h3>
            <button
              className="font-medium text-accent hover:underline"
              onClick={() => {
                setStatus('')
                setTrigger('')
              }}
            >
              Clear filters
            </button>
          </div>
        )}
      </section>
    </>
  )
}
