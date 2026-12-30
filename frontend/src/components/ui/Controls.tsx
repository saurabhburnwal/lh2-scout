import { Slot } from '@radix-ui/react-slot'
import { onlineManager } from '@tanstack/react-query'
import { CircleAlert, RotateCw, WifiOff } from 'lucide-react'
import { type ComponentProps, useSyncExternalStore } from 'react'

const subscribe = (notify: () => void) => onlineManager.subscribe(notify)

export function OfflineNotice() {
  const online = useSyncExternalStore(subscribe, () => onlineManager.isOnline())
  return online ? null : (
    <p role="status" className="flex items-center gap-2 bg-[#fff6e6] px-4 py-3 text-[13px] text-[#744707]">
      <WifiOff size={16} aria-hidden />
      You’re offline. Scout will refresh the results when you reconnect.
    </p>
  )
}

export function Button({
  asChild,
  kind = 'secondary',
  className = '',
  ...props
}: ComponentProps<'button'> & {
  asChild?: boolean
  kind?: 'primary' | 'secondary' | 'quiet' | 'icon'
}) {
  const Element = asChild ? Slot : 'button'
  return <Element className={'button ' + kind + ' ' + className} {...props} />
}

export function Problem({ error, retry }: { error: Error; retry: () => void }) {
  return (
    <div
      className="flex flex-wrap items-center gap-3 rounded-lg border border-[#edd5ce] bg-[#fff8f6] p-4 text-sm text-[#943630]"
      role="alert"
    >
      <CircleAlert size={17} aria-hidden />
      <p className="min-w-40 flex-1">{error.message}</p>
      <Button onClick={retry}>
        <RotateCw size={15} />
        Retry
      </Button>
    </div>
  )
}

export function Skeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div role="status" className="divide-line divide-y" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-5 px-5 py-5 motion-safe:animate-pulse">
          <span className="size-8 rounded-md bg-[#edf0ef]" />
          <span className="h-4 w-1/3 rounded bg-[#edf0ef]" />
          <span className="ml-auto h-4 w-1/5 rounded bg-[#edf0ef]" />
        </div>
      ))}
    </div>
  )
}
