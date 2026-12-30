import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, ChevronLeft, ChevronRight, Link2, X } from 'lucide-react'
import { api, assessmentRead } from '../../api/scout'
import type { Company } from '../../types'
import { Assessment } from '../opportunities/Assessment'
import { Button, OfflineNotice, Problem, Skeleton } from '../ui/Controls'
import { Dialog } from '../ui/Dialog'

interface Props {
  id: string
  companies: Company[]
  change: (id: string) => void
  close: () => void
}

export function Drawer({ id, companies, change, close }: Props) {
  const index = companies.findIndex((c) => c.id === id)
  const query = useQuery({
    ...assessmentRead,
    queryKey: ['company', id],
    queryFn: ({ signal }) => api.company(id, signal),
    refetchInterval: (q) =>
      q.state.data?.status === 'EVALUATING' && !q.state.error ? 5_000 : false,
  })
  const [copy, setCopy] = useState('')
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useEffect(() => {
    const dialog = document.querySelector('#detail')
    if (dialog) dialog.scrollTop = 0
    setCopy('')
    return () => clearTimeout(timer.current)
  }, [id])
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
  return (
    <Dialog id="detail" label="Company assessment" onDismiss={close}>
      <div className="sticky top-0 z-10 flex min-h-14 items-center gap-1 border-b border-line bg-white px-3 sm:px-5">
        <Button kind="icon" aria-label="Close assessment" onClick={close}>
          <X />
        </Button>
        <span className="mx-1 h-4 border-l border-line" aria-hidden />
        {index >= 0 && (
          <>
            <Button
              kind="icon"
              aria-label="Previous company"
              disabled={!index}
              onClick={() => change(companies[index - 1]!.id)}
            >
              <ChevronLeft />
            </Button>
            <span className="text-xs text-muted tabular-nums">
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
          </>
        )}
        <Button kind="quiet" className="ml-auto" aria-live="polite" onClick={copyUrl}>
          {copy === 'Link copied' ? <Check /> : <Link2 />}
          {copy || 'Copy link'}
        </Button>
      </div>
      <OfflineNotice />
      {query.isPending && !query.isPaused && <Skeleton rows={6} />}
      {query.error && (
        <div className="p-5">
          <Problem error={query.error} retry={query.refetch} />
        </div>
      )}
      {query.data && <Assessment key={id} company={query.data} />}
    </Dialog>
  )
}
