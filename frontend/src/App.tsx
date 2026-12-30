import { useState } from 'react'
import { useCompanies } from './components/companies/useCompanies'
import { Drawer } from './components/layout/Drawer'
import { Navigation } from './components/layout/Navigation'
import { ReviewDialog, type Action } from './components/layout/ReviewDialog'
import { Activity } from './components/runs/Activity'
import { Problem, Skeleton } from './components/ui/Controls'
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
  const asOf = workspace.dataUpdatedAt
  const controls = useCompanies(data?.companies ?? [])
  const show = (company: string, replace = false) =>
    navigate('/?company=' + encodeURIComponent(company), replace)
  return (
    <>
      <Navigation
        runs={runs}
        navigate={navigate}
        onAction={setAction}
        runDisabled={dispatching || active(current)}
      />
      <main className={id ? 'workspace split' : 'workspace'}>
        <div key={runs ? 'history' : 'companies'} className="wrap list-pane">
          <h1>{runs ? 'Run history' : 'Partnership research'}</h1>
          {workspace.error && <Problem error={workspace.error} retry={workspace.refetch} />}
          {progress.error && <Problem error={progress.error} retry={progress.refetch} />}
          {workspace.isPending && <Skeleton rows={6} />}
          {data &&
            (runs ? (
              <RunHistory data={data} current={current} asOf={asOf} />
            ) : (
              <>
                <Activity run={current} asOf={asOf} />
                <Companies asOf={asOf} controls={controls} selected={id} open={show} />
              </>
            ))}
        </div>
        {id && (
          <Drawer
            id={id}
            companies={controls.visible}
            change={(newId) => show(newId, true)}
            close={close}
          />
        )}
      </main>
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
