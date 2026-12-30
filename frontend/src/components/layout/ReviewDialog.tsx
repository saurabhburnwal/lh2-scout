import { useRef, useState, type FormEvent } from 'react'
import { ArrowUpRight, FileSpreadsheet, KeyRound, LoaderCircle, Play, X } from 'lucide-react'
import { api } from '../../api/scout'
import { Button } from '../ui/Controls'
import type { Run } from '../../types'
import { Dialog } from '../ui/Dialog'

export type Action = 'sheet' | 'run'

interface Props {
  action: Action
  close: () => void
  setDispatching: (value: boolean) => void
  onStart: (run: Run) => void
}

export function ReviewDialog({ action, close, onStart, setDispatching }: Props) {
  const field = useRef<HTMLInputElement>(null)
  const busy = useRef(false)
  const [pending, setPending] = useState(false)
  const [message, setMessage] = useState('')
  const [url, setUrl] = useState('')
  const run = action === 'run'

  function cancel() {
    if (field.current) field.current.value = ''
    close()
  }

  // Deliberately keep credentials out of the query/mutation cache. Only an
  // explicit form submission can dispatch. The lock precedes the first await.
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const input = field.current
    if (busy.current || !input || url) return
    if (!input.value.trim()) {
      setMessage('Enter your reviewer code.')
      input.focus()
      return
    }
    busy.current = true
    setPending(true)
    if (run) setDispatching(true)
    setMessage('')
    try {
      const request = run ? api.start(input.value) : api.sheet(input.value)
      input.value = ''
      const result = await request
      if (typeof result === 'string') setUrl(result)
      else {
        onStart(result)
        if (input.isConnected) close()
      }
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Unable to verify access.')
      input.focus()
    } finally {
      busy.current = false
      setPending(false)
      if (run) setDispatching(false)
    }
  }

  return (
    <Dialog id="auth" label={run ? 'Run a scan' : 'Open the input Sheet'} onDismiss={cancel}>
      <form onSubmit={submit} className="p-6" autoComplete="off">
        <div className="flex items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 text-lg font-semibold tracking-tight">
            <KeyRound size={19} className="text-accent" aria-hidden />
            {run ? 'Run a scan' : 'Open the input Sheet'}
          </h2>
          <Button kind="icon" aria-label="Close" type="button" onClick={cancel}>
            <X />
          </Button>
        </div>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          {run
            ? 'Scan new and edited rows, resume eligible retries and finish pending Sheet updates. Closed failures stay on hold.'
            : 'Add a company name, website and optional country to the research queue.'}
        </p>
        {url ? (
          <Button asChild kind="primary" className="mt-5 w-full">
            <a href={url} target="_blank" rel="noopener noreferrer" autoFocus>
              Continue to Google Sheets <ArrowUpRight />
            </a>
          </Button>
        ) : (
          <>
            <label htmlFor="code" className="mt-5 mb-2 block text-sm font-medium">
              Reviewer code
            </label>
            <input
              type="password"
              autoFocus
              maxLength={150}
              autoComplete="off"
              id="code"
              ref={field}
              className="input w-full"
              readOnly={pending}
              placeholder="Enter private code"
              aria-describedby="validation"
              aria-invalid={!!message}
              onChange={() => setMessage('')}
            />
            <p id="validation" className="mt-2 text-[13px] text-critical" role="alert">
              {message}
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <Button type="button" onClick={cancel}>
                Cancel
              </Button>
              <Button type="submit" kind="primary" disabled={pending}>
                {pending ? (
                  <LoaderCircle className="motion-safe:animate-spin" />
                ) : run ? (
                  <Play />
                ) : (
                  <FileSpreadsheet />
                )}
                {pending ? 'Checking…' : run ? 'Start scan' : 'Unlock Sheet'}
              </Button>
            </div>
          </>
        )}
      </form>
    </Dialog>
  )
}
