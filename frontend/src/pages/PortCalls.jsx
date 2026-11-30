import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { post } from '../api.js'
import { useAuth } from '../auth.jsx'
import { Notice, Section, StatusBadge } from '../components.jsx'
import { fmtTime } from '../format.js'
import { useFetch } from '../useFetch.js'

// Status filters. "Active" = every call still in the port's hands (not departed).
const FILTERS = [
  { key: 'active',   label: 'Active',   match: (s) => s !== 'Departed' },
  { key: 'expected', label: 'Expected', match: (s) => s === 'Expected', dot: 's-expected' },
  { key: 'waiting',  label: 'Waiting',  match: (s) => s === 'Waiting',  dot: 's-waiting' },
  { key: 'berthed',  label: 'Berthed',  match: (s) => s === 'Berthed',  dot: 's-berthed' },
  { key: 'departed', label: 'Departed', match: (s) => s === 'Departed', dot: 's-departed' },
  { key: 'all',      label: 'All',      match: () => true },
]

export default function PortCalls() {
  const { can } = useAuth()
  const calls = useFetch('/port-calls')
  const [busy, setBusy] = useState(null)       // call_id being allocated
  const [notice, setNotice] = useState(null)

  // the filter lives in the URL (?status=waiting&q=godavari): refresh and Back keep it
  const [params, setParams] = useSearchParams()
  const status = FILTERS.some((f) => f.key === params.get('status')) ? params.get('status') : 'active'
  const q = params.get('q') ?? ''
  const update = (changes) => {
    const next = new URLSearchParams(params)
    Object.entries(changes).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)))
    setParams(next, { replace: true })
  }

  const all = calls.data ?? []
  const counts = useMemo(() => Object.fromEntries(FILTERS.map((f) => [f.key, all.filter((c) => f.match(c.call_status)).length])), [all])
  const rows = useMemo(() => {
    const f = FILTERS.find((x) => x.key === status)
    const term = q.trim().toLowerCase()
    return all.filter((c) => f.match(c.call_status) && (!term ||
      [c.vessel_name, c.agent, c.berth_number, String(c.call_id)].some((v) => v && String(v).toLowerCase().includes(term))))
  }, [all, status, q])

  async function allocate(call) {
    setBusy(call.call_id)
    try {
      const r = await post(`/port-calls/${call.call_id}/allocate`)
      setNotice({ kind: 'ok', title: `Berth ${r.berth} booked for ${call.vessel_name}`,
                  text: `${fmtTime(r.berth_start)} → ${fmtTime(r.berth_end)} (allocate_berth picked the earliest free berth that fits).` })
      calls.reload()
    } catch (e) {
      setNotice({ kind: 'error', title: 'The database refused the allocation', text: e.message })
    } finally {
      setBusy(null)
    }
  }

  return (
    <Section title="Port calls" subtitle="Every ship visit. Calls without a berth can be allocated with the allocate_berth() stored procedure."
             loading={calls.loading} error={calls.error}>
      <Notice notice={notice} onClose={() => setNotice(null)} />

      <div className="filter-bar">
        <div className="filter-chips" role="tablist" aria-label="Filter by status">
          {FILTERS.map((f) => (
            <button key={f.key} role="tab" aria-selected={status === f.key}
                    className={`filter-chip${status === f.key ? ' is-on' : ''}`}
                    onClick={() => update({ status: f.key === 'active' ? null : f.key })}>
              {f.dot && <span className={`badge-dot ${f.dot}`} aria-hidden="true" />}
              {f.label}<span className="filter-count">{counts[f.key] ?? 0}</span>
            </button>
          ))}
        </div>
        <input className="filter-search" type="search" value={q} placeholder="Search vessel, call no., agent, berth"
               aria-label="Search port calls" onChange={(e) => update({ q: e.target.value })} />
      </div>
      <p className="muted small filter-summary">
        Showing {rows.length} of {all.length} calls{q && <> matching “{q}”</>}
      </p>

      <table>
        <thead>
          <tr><th>#</th><th>Vessel</th><th>Agent</th><th>Status</th><th>ETA</th><th>Berth</th><th>Planned window</th><th></th></tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.call_id}>
              <td className="muted">{c.call_id}</td>
              <td>
                <strong>{c.vessel_name}</strong>
                <div className="muted small">{c.vessel_type} · {c.loa} m · {c.draft} m draft</div>
              </td>
              <td>{c.agent}</td>
              <td><StatusBadge status={c.call_status} /></td>
              <td>
                {fmtTime(c.eta)}
                {c.predicted_eta && <div className="muted small">ML: {fmtTime(c.predicted_eta)}</div>}
              </td>
              <td>{c.berth_number ?? <span className="muted">none</span>}</td>
              <td>{c.berth_start ? `${fmtTime(c.berth_start)} → ${fmtTime(c.berth_end)}` : '—'}</td>
              <td className="right">
                {can('allocateBerth') && !c.berth_number && c.call_status !== 'Departed' && (
                  <button onClick={() => allocate(c)} disabled={busy !== null}>
                    {busy === c.call_id ? 'Allocating…' : 'Allocate berth'}
                  </button>
                )}
              </td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr><td colSpan={8} className="muted center">No port calls match this filter.</td></tr>
          )}
        </tbody>
      </table>
    </Section>
  )
}
