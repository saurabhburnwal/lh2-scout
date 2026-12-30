import { Building2, Clock3, History } from 'lucide-react'
import type { MouseEvent } from 'react'

export function Navigation({
  runs,
  navigate,
}: {
  runs: boolean
  navigate: (path: string) => void
}) {
  function go(event: MouseEvent<HTMLAnchorElement>) {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
    event.preventDefault()
    const path = event.currentTarget.getAttribute('href')!
    if (path !== location.pathname + location.search) navigate(path)
    window.scrollTo(0, 0)
  }
  return (
    <header className="navigation">
      <div className="wrap flex items-center">
        <a href="/" onClick={go} className="brand">
          <img src="/static/mark.svg" width="30" height="30" alt="" />
          LH2 Scout
        </a>
        <nav aria-label="Workspace">
          <a href="/" onClick={go} aria-current={!runs ? 'page' : undefined}>
            <Building2 />
            Companies
          </a>
          <a href="/?view=runs" onClick={go} aria-current={runs ? 'page' : undefined}>
            <History />
            Run history
          </a>
        </nav>
        <div
          className="schedule"
          title="Configured for minutes 07, 22, 37 and 52 of each hour (UTC). GitHub may delay jobs."
        >
          <Clock3 size={15} /> Scheduled every 15 min
        </div>
      </div>
    </header>
  )
}
