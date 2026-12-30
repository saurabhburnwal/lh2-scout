import { ArrowDownRight, ArrowUpRight, CircleHelp, Minus } from 'lucide-react'
import { label } from '../../lib/format'

const choices = {
  PRIORITIZE: { Icon: ArrowUpRight, color: 'text-[#126049] bg-[#e7f4ec]' },
  INVESTIGATE: { Icon: Minus, color: 'text-[#865110] bg-[#fff3d9]' },
  DEPRIORITIZE: { Icon: ArrowDownRight, color: 'text-[#9e3f36] bg-[#fcecea]' },
}

export function Fit({ value }: { value: string }) {
  const { Icon, color } = Object.hasOwn(choices, value)
    ? choices[value as keyof typeof choices]
    : { Icon: CircleHelp, color: 'text-[#535d68] bg-[#f0f2f4]' }
  return (
    <span
      className={
        'inline-flex w-fit items-center gap-1 rounded-[5px] px-2 py-1 text-[12px] font-medium leading-4 ' +
        color
      }
    >
      <Icon size={14} strokeWidth={2} aria-hidden />
      <span data-field="fit">{label(value)}</span>
    </span>
  )
}

export function Confidence({ value }: { value: string }) {
  const level = ['LOW', 'MEDIUM', 'HIGH'].indexOf(value) + 1
  return (
    <span className="inline-flex items-center gap-[7px] text-[13px] text-[#404b50]">
      {level > 0 && (
        <span className="signal" data-level={level} aria-hidden>
          <i />
          <i />
          <i />
        </span>
      )}
      <span data-field="confidence">{label(value)}</span>
    </span>
  )
}
