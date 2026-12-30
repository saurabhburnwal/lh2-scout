import { ArrowUpRight, Clock3, Play, Table2 } from 'lucide-react'
import type { MouseEvent } from 'react'
import { Button } from '../ui/Controls'
import type { Action } from './ReviewDialog'

interface Props {
  runs: boolean
  navigate: (path: string) => void
  onAction: (action: Action) => void
  runDisabled: boolean
}

export function Navigation({ runs, navigate, onAction, runDisabled }: Props) {
  function go(event: MouseEvent<HTMLAnchorElement>) {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
    event.preventDefault()
    const path = event.currentTarget.getAttribute('href')!
    if (path !== location.pathname + location.search) navigate(path)
    document.querySelector('.list-pane')?.scrollTo(0, 0)
    window.scrollTo(0, 0)
  }
  return (
    <header className="navigation">
      <div className="wrap">
        <a href="/" onClick={go} className="brand">
          <img src="/static/mark.svg" width="44" height="44" alt="" />
          LH2 Scout
        </a>
        <nav aria-label="Workspace">
          <a href="/" onClick={go} aria-current={!runs ? 'page' : undefined}>
            Companies
          </a>
          <a href="/?view=runs" onClick={go} aria-current={runs ? 'page' : undefined}>
            Run history
          </a>
        </nav>
        <div
          className="schedule"
          title="Configured for minutes 07, 22, 37 and 52 of each hour (UTC). GitHub may delay jobs."
        >
          <Clock3 size={21} aria-hidden /> Every 15 min
        </div>
        <div className="actions">
          <Button onClick={() => onAction('sheet')}>
            <Table2 aria-hidden /> Open Sheet <ArrowUpRight aria-hidden />
          </Button>
          <Button kind="primary" disabled={runDisabled} onClick={() => onAction('run')}>
            <Play aria-hidden /> Run now
          </Button>
        </div>
      </div>
    </header>
  )
}
