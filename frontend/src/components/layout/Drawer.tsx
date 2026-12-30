import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, ChevronLeft, ChevronRight, Link2, X } from 'lucide-react'
import { api } from '../../api/scout'
import type { Company } from '../../types'
import { Assessment } from '../opportunities/Assessment'
import { Button, Problem, Skeleton } from '../ui/Controls'
import { Dialog } from '../ui/Dialog'

interface Props {
  id: string
  companies: Company[]
  change: (id: string) => void
  close: () => void
}

const wide = window.matchMedia('(min-width: 1200px)')
function subscribe(notify: () => void) {
  wide.addEventListener('change', notify)
  return () => wide.removeEventListener('change', notify)
}

export function Drawer({ id, companies, change, close }: Props) {
  const desktop = useSyncExternalStore(subscribe, () => wide.matches)
  const index = companies.findIndex((c) => c.id === id)
  const query = useQuery({
    queryKey: ['company', id],
    queryFn: ({ signal }) => api.company(id, signal),
    refetchInterval: (q) =>
      q.state.data?.status === 'EVALUATING' && !q.state.error ? 5_000 : false,
  })
  const returnFocus = useRef<HTMLElement | null>(null)
  const [copy, setCopy] = useState('')
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useLayoutEffect(() => {
    document.getElementById('detail')?.scrollTo(0, 0)
    setCopy('')
    return () => clearTimeout(timer.current)
  }, [id])

  useEffect(() => {
    if (!desktop) return
    function escape(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
      if (!document.querySelector('dialog[open]')) close()
    }
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [desktop, close])

  useLayoutEffect(() => {
    if (!desktop) return
    const row = document.querySelector<HTMLElement>('#rows [data-selected="true"] a')
    returnFocus.current = row ?? document.querySelector('input[type="search"]')
    row?.closest('tr')?.scrollIntoView({ block: 'nearest' })
    if (row?.matches(':focus-visible')) {
      document.getElementById('detail')?.focus({ preventScroll: true })
    }
  }, [desktop, id, index])

  useLayoutEffect(() => {
    if (!desktop) return
    return () => {
      returnFocus.current?.focus({ preventScroll: true })
    }
  }, [desktop])

  async function copyUrl() {
    try {
      await navigator.clipboard.writeText(location.href)
      setCopy('Link copied')
    } catch {
      setCopy('Use address bar')
    }
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setCopy(''), 2000)
  }

  const content = (
    <>
      <div className="detail-toolbar">
        <span className="toolbar-title">Company assessment</span>
        {index >= 0 && (
          <div className="company-pager">
            <Button
              kind="icon"
              aria-label="Previous company"
              disabled={!index}
              onClick={() => change(companies[index - 1]!.id)}
            >
              <ChevronLeft />
            </Button>
            <span className="text-[13px] text-muted tabular-nums">
              {index + 1} of {companies.length}
            </span>
            <Button
              kind="icon"
              aria-label="Next company"
              disabled={index === companies.length - 1}
              onClick={() => change(companies[index + 1]!.id)}
            >
              <ChevronRight />
            </Button>
          </div>
        )}
        <Button kind="quiet" className="ml-auto" aria-live="polite" onClick={copyUrl}>
          {copy === 'Link copied' ? <Check /> : <Link2 />}
          {copy || 'Copy link'}
        </Button>
        <Button kind="icon" aria-label="Close assessment" onClick={close}>
          <X />
        </Button>
      </div>
      {query.isPending && <Skeleton rows={6} />}
      {query.error && (
        <div className="p-5">
          <Problem error={query.error} retry={query.refetch} />
        </div>
      )}
      {query.data && <Assessment key={id} company={query.data} />}
    </>
  )
  return desktop ? (
    <aside id="detail" aria-label="Company assessment" tabIndex={0}>
      {content}
    </aside>
  ) : (
    <Dialog id="detail" label="Company assessment" onDismiss={close}>
      {content}
    </Dialog>
  )
}
