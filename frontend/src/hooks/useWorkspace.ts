import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { api, assessmentRead } from '../api/scout'
import type { Run } from '../types'

const empty: Run[] = []
export const active = (r?: Run) => r?.status === 'queued' || r?.status === 'running'

export function useWorkspace() {
  const cache = useQueryClient()
  const [submitted, setSubmitted] = useState<Run>()
  // GitHub may complete a run before the worker has saved its final status.
  // Keep that observation until the database catches up or a newer run arrives.
  const [terminal, setTerminal] = useState<Run>()
  const workspace = useQuery({
    ...assessmentRead,
    queryKey: ['workspace'],
    queryFn: ({ signal }) => api.companies(signal),
    refetchInterval: 60_000,
  })
  const history = workspace.data?.history ?? empty
  const latest = history[0]
  const pending = submitted ?? (active(latest) && latest?.id !== terminal?.id ? latest : undefined)
  const progress = useQuery({
    queryKey: ['run', pending?.id],
    enabled: Boolean(pending),
    queryFn: ({ signal }) => api.run(pending!.id, signal),
    refetchInterval: (q) => (q.state.error || !active(q.state.data) ? false : 5_000),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    staleTime: Infinity,
  })
  const observed = progress.data
  useEffect(() => {
    if (!observed || active(observed)) return
    setTerminal(observed)
    setSubmitted(undefined)
    void cache.invalidateQueries({ queryKey: ['workspace'] })
    void cache.invalidateQueries({ queryKey: ['company'] })
  }, [observed, cache])

  useEffect(() => {
    if (submitted && history.some((item) => item.id === submitted.id && !active(item))) {
      setSubmitted(undefined)
    }
  }, [history, submitted])

  const newer =
    terminal &&
    (!latest ||
      (latest.id === terminal.id && active(latest)) ||
      (latest.id !== terminal.id && Number(terminal.id) > Number(latest.id)))
  const current = observed ?? pending ?? (newer ? terminal : latest)
  return { workspace, progress, current, setSubmitted }
}
