'use client'

import { useEffect, useState } from 'react'
import { Flag, ArrowUpRight } from 'lucide-react'
import { API_ENDPOINTS } from '@/utils/api'

type Race = {
  session_id: string
  year: number
  round_number: number
  event_name: string
  circuit: string
}
type Phase = 'loading' | 'ready' | 'offline' | 'empty'

export function RacePicker({
  onSelect,
  disabled,
}: {
  onSelect: (question: string) => void
  disabled: boolean
}) {
  const [races, setRaces] = useState<Race[]>([])
  const [phase, setPhase] = useState<Phase>('loading')
  const [attempt, setAttempt] = useState(0)
  const [selected, setSelected] = useState('')
  const race = races.find((r) => r.session_id === selected)

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    const timer = setTimeout(() => controller.abort(), 10000)
    async function load() {
      setPhase('loading')
      try {
        const res = await fetch(API_ENDPOINTS.races + '?limit=200', {
          signal: controller.signal,
        })
        if (!res.ok) throw new Error('Unavailable')
        const page = await res.json()
        if (!Array.isArray(page.races)) throw new Error('Missing catalogue')
        if (!active) return
        setRaces(page.races)
        setSelected(page.races[0]?.session_id ?? '')
        setPhase(page.races.length ? 'ready' : 'empty')
      } catch {
        if (active) setPhase('offline')
      } finally {
        clearTimeout(timer)
      }
    }
    void load()
    return () => {
      active = false
      clearTimeout(timer)
      controller.abort()
    }
  }, [attempt])

  if (phase !== 'ready' || !race) {
    return (
      <div
        role="status"
        className="mt-5 flex items-center gap-3 text-xs text-text-secondary"
      >
        <span>
          {phase === 'loading'
            ? 'Checking race coverage…'
            : phase === 'empty'
              ? 'No race results have been loaded.'
              : 'Race catalogue offline. You can still explore the simulated lap.'}
        </span>
        {phase !== 'loading' && (
          <button
            className="underline underline-offset-4 hover:text-white"
            onClick={() => setAttempt((n) => n + 1)}
          >
            Retry
          </button>
        )}
      </div>
    )
  }

  return (
    <section className="relative mt-6 overflow-hidden rounded-2xl border border-white/10 bg-gradient-to-br from-surface-hover to-background-secondary p-5">
      <div
        aria-hidden="true"
        className="absolute inset-y-0 right-0 w-1 bg-f1-red"
      />
      <label
        htmlFor="race-session"
        className="mb-3 flex items-center gap-2 font-mono text-xs uppercase tracking-widest text-text-secondary"
      >
        <Flag size={14} aria-hidden="true" className="text-f1-redLight" />{' '}
        Loaded race results
      </label>
      <select
        id="race-session"
        value={selected}
        onChange={(e) => setSelected(e.target.value)}
        className="w-full rounded-lg border border-white/10 bg-background-secondary px-3 py-2 text-base text-white"
      >
        {races.map((r) => (
          <option key={r.session_id} value={r.session_id}>
            {r.year} · R{r.round_number} · {r.event_name}
          </option>
        ))}
      </select>
      <div
        key={selected}
        className="mt-4 flex flex-wrap items-center justify-between gap-3 motion-safe:animate-fade-in"
      >
        <span className="text-sm text-text-secondary">{race.circuit}</span>
        <button
          type="button"
          disabled={disabled}
          onClick={() =>
            onSelect(
              `Show the podium and finishing gaps for the ${race.year} ${race.event_name} race.`,
            )
          }
          className="flex items-center gap-2 rounded-full bg-white px-4 py-2 text-sm font-semibold text-background-primary hover:bg-white/90 disabled:opacity-50 motion-safe:transition-colors"
        >
          Ask about the podium <ArrowUpRight size={15} aria-hidden="true" />
        </button>
      </div>
    </section>
  )
}
