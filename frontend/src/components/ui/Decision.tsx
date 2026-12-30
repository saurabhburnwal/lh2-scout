import { label } from '../../lib/format'

export function Monogram({ name }: { name: string }) {
  const letter = name.match(/[\p{L}\p{N}]/u)?.[0] ?? '·'
  const shade = Array.from(name).reduce((sum, char) => sum + char.charCodeAt(0), 0) % 8
  return (
    <span className="initials" data-shade={shade} aria-hidden>
      {letter.toUpperCase()}
    </span>
  )
}

export function Fit({ value }: { value: string }) {
  return (
    <span className="fit" data-fit={value}>
      <span data-field="fit">{label(value)}</span>
    </span>
  )
}

export function Confidence({ value }: { value: string }) {
  const level = ['LOW', 'MEDIUM', 'HIGH'].indexOf(value) + 1
  return (
    <span className="inline-flex items-center gap-2.5">
      {level > 0 && (
        <span className="signal" data-level={level} aria-hidden>
          <i />
          <i />
          <i />
          <i />
        </span>
      )}
      <span data-field="confidence">{label(value)}</span>
    </span>
  )
}
