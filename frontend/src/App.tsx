import { ArrowUpRight, FileSpreadsheet, Play } from 'lucide-react'
import { useState } from 'react'
import { useCompanies } from './components/companies/useCompanies'
import { Drawer } from './components/layout/Drawer'
import { Navigation } from './components/layout/Navigation'
import { ReviewDialog, type Action } from './components/layout/ReviewDialog'
import { Activity } from './components/runs/Activity'
import { Button, OfflineNotice, Problem, Skeleton } from './components/ui/Controls'
import { useRoute } from './hooks/useRoute'
import { active, useWorkspace } from './hooks/useWorkspace'
import { Companies } from './pages/Companies'
import { RunHistory } from './pages/RunHistory'

export default function App() {
  const { id, runs, navigate, close } = useRoute()
  const { workspace, progress, current, setSubmitted } = useWorkspace()
  const [action, setAction] = useState<Action>()
  const [dispatching, setDispatching] = useState(false)
  const data = workspace.data
  const controls = useCompanies(data?.companies ?? [])
  const sheet = () => setAction('sheet')
  const show = (company: string, replace = false) =>
    navigate('/?company=' + encodeURIComponent(company), replace)
  return (
    <>
      <Navigation runs={runs} navigate={navigate} />
      <main className="wrap pb-16">
        <div className="page-heading">
          <div>
            <h1>{runs ? 'Run history' : 'Partnership research'}</h1>
            <p>
              {runs
                ? 'Compare scheduled scans, manual requests and Sheet updates.'
                : 'Review potential datasets, check the evidence and plan your outreach.'}
            </p>
          </div>
          <div className="actions flex items-center gap-2.5">
            <Button onClick={sheet}>
              <FileSpreadsheet className="text-accent" />
              Open Sheet
              <ArrowUpRight className="text-muted" />
            </Button>
            <Button
              kind="primary"
              disabled={dispatching || active(current)}
              onClick={() => setAction('run')}
            >
              <Play size={15} />
              Run now
            </Button>
          </div>
        </div>
        <div className="flex flex-col gap-5">
          {!id && <OfflineNotice />}
          {workspace.error && <Problem error={workspace.error} retry={workspace.refetch} />}
          {progress.error && <Problem error={progress.error} retry={progress.refetch} />}
          {workspace.isPending && !workspace.isPaused && (
            <div className="surface">
              <Skeleton rows={6} />
            </div>
          )}
          {data &&
            (runs ? (
              <RunHistory data={data} current={current} />
            ) : (
              <>
                <Activity
                  run={current}
                  scheduled={data.last_schedule}
                  cleanScheduled={data.last_clean_schedule}
                  timer={data.runs.find((item) => item.source === 'cron-job.org')}
                />
                {data.scope === 'unfiltered' && (
                  <p className="text-muted">Showing all saved assessments. Counts include historical results that may no longer be in the Sheet.</p>
                )}
                {data.scope === 'awaiting_snapshot' && (
                  <p className="text-muted">Waiting for a complete Sheet read to confirm current rows.</p>
                )}
                <Companies
                  sheetRows={data.scope === 'current' ? data.sheet_row_count ?? undefined : undefined}
                  controls={controls}
                  total={data.companies.length}
                  selected={id}
                  open={show}
                  sheet={sheet}
                />
              </>
            ))}
        </div>
      </main>
      {id && (
        <Drawer
          id={id}
          companies={controls.visible}
          change={(newId) => show(newId, true)}
          close={close}
        />
      )}
      {action && (
        <ReviewDialog
          action={action}
          setDispatching={setDispatching}
          close={() => setAction(undefined)}
          onStart={setSubmitted}
        />
      )}
    </>
  )
}
