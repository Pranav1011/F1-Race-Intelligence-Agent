import { ChevronDown, Database } from 'lucide-react'
import type { LookupRound } from '@/types'

const outcomes = {
  data: {
    label: 'Data returned',
    tone: 'text-emerald-300',
    fill: 'bg-emerald-400',
  },
  empty: { label: 'No data', tone: 'text-amber-300', fill: 'bg-amber-400' },
  failed: { label: 'Failed', tone: 'text-rose-300', fill: 'bg-rose-400' },
}

function duration(ms: number) {
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(2)} s`
}

export function LookupReport({ rounds }: { rounds: LookupRound[] }) {
  const calls = rounds.flatMap((round) => round.calls)
  if (!calls.length) return null
  const returned = calls.filter((c) => c.outcome === 'data').length
  const total = rounds.reduce((sum, round) => sum + round.duration_ms, 0)
  const longest = Math.max(1, ...calls.map((c) => c.duration_ms))

  return (
    <details className="lookup-report group mt-3 rounded-xl border border-white/10 bg-background-secondary">
      <summary className="flex flex-wrap cursor-pointer list-none items-center gap-x-3 gap-y-1 rounded-xl px-4 py-3 text-xs [&::-webkit-details-marker]:hidden">
        <Database
          aria-hidden="true"
          size={15}
          className="text-text-secondary"
        />
        <span className="font-medium text-text-primary">Data lookups</span>
        <span
          className={
            returned === calls.length ? 'text-emerald-300' : 'text-amber-300'
          }
        >
          {returned}/{calls.length} returned data
        </span>
        <span className="ml-auto font-mono text-text-secondary">
          {duration(total)}
        </span>
        <ChevronDown
          aria-hidden="true"
          size={14}
          className="motion-safe:transition-transform group-open:rotate-180"
        />
      </summary>
      <div className="border-t border-white/10 p-4 text-xs">
        {rounds.map((round, index) => (
          <section className="mb-4" key={index}>
            <h4 className="flex justify-between font-mono text-[11px] uppercase tracking-widest text-text-secondary">
              <span>Attempt {index + 1}</span>
              <span>{duration(round.duration_ms)}</span>
            </h4>
            {!round.calls.length && <p className="mt-2">No tools ran.</p>}
            {round.calls.map((call, i) => {
              const outcome = outcomes[call.outcome]
              return (
                <div key={i} className="mt-3">
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                    <span className="font-medium text-text-primary">
                      {call.source}
                    </span>
                    <span className="break-all text-text-secondary">
                      {call.tool.replaceAll('_', ' ')}
                    </span>
                    <span className={outcome.tone}>{outcome.label}</span>
                    <span className="ml-auto font-mono tabular-nums">
                      {duration(call.duration_ms)}
                    </span>
                  </div>
                  <div
                    aria-hidden="true"
                    className="mt-1.5 h-1 overflow-hidden rounded-full bg-white/10"
                  >
                    <div
                      className={`lookup-bar h-full origin-left rounded-full ${outcome.fill}`}
                      style={{
                        width: `${(100 * call.duration_ms) / longest}%`,
                      }}
                    />
                  </div>
                </div>
              )
            })}
          </section>
        ))}
        <p className="leading-relaxed text-text-secondary">
          Bars compare individual tool times. Parallel calls overlap. The total
          measures retrieval only.
        </p>
      </div>
    </details>
  )
}
