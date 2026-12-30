import { Ban, CheckCircle2, ChevronDown, CircleDashed, CircleSlash2, TriangleAlert } from 'lucide-react'
import { useId, useState } from 'react'
import type { Evidence, Scorecard } from '../../types'
import { Citations, type Cite } from '../evidence/EvidenceExplorer'

const states = {
  supported: { Icon: CheckCircle2, text: 'Supported', color: 'text-accent' },
  restricted: { Icon: Ban, text: 'Restricted', color: 'text-critical' },
  partial: { Icon: CircleSlash2, text: 'Partial', color: 'text-[#865110]' },
  unknown: { Icon: CircleDashed, text: 'Unknown', color: 'text-muted' },
}

interface Props {
  card: Scorecard
  sources: Evidence[]
  onCite: Cite
}

export function EvidenceCoverage({ card, sources, onCite }: Props) {
  const [expanded, setExpanded] = useState(false)
  const id = useId()
  const { score, factors, blockers } = card
  const restricted = factors.some((item) => item.state === 'restricted')
  return (
    <div className="rounded-lg border border-line text-[13px]">
      <button
        type="button"
        aria-expanded={expanded}
        aria-controls={id}
        onClick={() => setExpanded(!expanded)}
        className="grid w-full grid-cols-[1fr_auto_auto] items-center gap-x-2 gap-y-2 rounded-lg px-3.5 py-3 text-left hover:bg-[#f7faf9]"
      >
        <span className="font-semibold">Evidence coverage</span>
        <span className="font-semibold tabular-nums">{score}/100</span>
        <ChevronDown size={16} aria-hidden className={expanded ? 'rotate-180' : ''} />
        <span className="col-span-3 flex gap-1" aria-hidden>
          {factors.map(({ key, weight, state }) => (
            <span key={key} data-state={state} style={{ flexGrow: weight }} className="coverage-bar" />
          ))}
        </span>
      </button>
      {!expanded && (restricted || blockers.length > 0) && (
        <div className="flex items-start gap-2 px-3.5 pb-3 text-critical">
          <TriangleAlert size={15} aria-hidden className="mt-0.5" />
          <div className="min-w-0">
            {blockers.length > 0
              ? blockers.map((reason) => <p key={reason}>{reason}</p>)
              : 'Check the documented restriction before outreach.'}
          </div>
        </div>
      )}
      <div id={id} hidden={!expanded}>
        {expanded && (
          <>
            <p className="border-y border-line bg-(--faint) px-3.5 py-2.5 text-xs leading-relaxed text-muted">
              Coverage measures how much the sources establish. A clear restriction counts in full,
              partial evidence counts half and unknowns earn zero. Assess fit and licensing separately.
            </p>
            <ul className="divide-y divide-line px-3.5">
              {factors.map((item) => {
                const { Icon, text, color } = states[item.state]
                return (
                  <li data-factor={item.key} key={item.key} className="py-3">
                    <div className="mb-1 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 font-medium sm:grid-cols-[auto_1fr_auto]">
                      <span>{item.label}</span>
                      <span className="text-xs font-normal text-muted">{item.weight}% weight</span>
                      <span
                        className={'col-start-2 row-start-1 inline-flex items-center gap-1 text-xs sm:col-start-3 ' + color}
                      >
                        <Icon size={13} aria-hidden />
                        {text}
                      </span>
                    </div>
                    <p className="text-muted">{item.reason}</p>
                    <Citations ids={item.evidence_ids} sources={sources} onCite={onCite} />
                  </li>
                )
              })}
            </ul>
          </>
        )}
      </div>
    </div>
  )
}
