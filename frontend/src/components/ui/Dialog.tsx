import { useLayoutEffect, useRef, type ReactNode } from 'react'

interface Props {
  id: string
  label: string
  onDismiss: () => void
  children: ReactNode
}

export function Dialog({ id, label, onDismiss, children }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const dialog = ref.current!
    const source = document.activeElement
    dialog.showModal()
    dialog.querySelector<HTMLInputElement>('input')?.focus()
    return () => {
      dialog.close()
      if (source instanceof HTMLElement && source.isConnected) source.focus({ preventScroll: true })
    }
  }, [])
  return (
    <dialog
      id={id}
      aria-label={label}
      ref={ref}
      onCancel={(e) => {
        e.preventDefault()
        onDismiss()
      }}
      onClick={(e) => {
        if (e.target !== e.currentTarget) return
        const rect = e.currentTarget.getBoundingClientRect()
        if (
          e.clientX < rect.left ||
          e.clientX > rect.right ||
          e.clientY < rect.top ||
          e.clientY > rect.bottom
        )
          onDismiss()
      }}
    >
      {children}
    </dialog>
  )
}
