// LIVE MAP: latest AIS position of every ship with an open port call.
// Positions come from MongoDB (ship_location), names and call status from
// PostgreSQL; the backend joins them by MMSI (routers/map.py).
import 'leaflet/dist/leaflet.css'
import L from 'leaflet'
import { useEffect, useMemo, useRef, useState } from 'react'
import { MapContainer, Marker, Polygon, Polyline, TileLayer, Tooltip, useMap } from 'react-leaflet'
import { Legend, STATUS_ORDER } from '../charts.jsx'
import { StatusBadge } from '../components.jsx'
import { fmtTime } from '../format.js'
import { useFetch } from '../useFetch.js'

const ORDER = { Berthed: 0, Waiting: 1, Expected: 2 }
// OpenStreetMap's free tiles (attribution required); CSS tones them down to
// match the app, and inverts them in dark mode (see .map-tiles in styles.css)
const TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'

// follow the app's light/dark toggle (it sets data-theme on <html>)
function useThemeName() {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme || 'light')
  useEffect(() => {
    const obs = new MutationObserver(() => setTheme(document.documentElement.dataset.theme || 'light'))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => obs.disconnect()
  }, [])
  return theme
}

// a hull seen from above, bow up, rotated to the ship's course
function shipIcon(status, course, selected) {
  const size = selected ? 30 : 22
  return L.divIcon({
    className: '',
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
    html: `<div class="ship-icon s-${status.toLowerCase()}${selected ? ' is-selected' : ''}"
                style="width:${size}px;height:${size}px;transform:rotate(${course ?? 0}deg)">
             <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 1.5 L14.5 8 L14.5 18 L5.5 18 L5.5 8 Z"/></svg>
           </div>`,
  })
}

function FitOnce({ points }) {
  const map = useMap()
  const done = useRef(false)
  useEffect(() => {
    if (done.current || points.length === 0) return
    map.fitBounds(L.latLngBounds(points), { padding: [40, 40], maxZoom: 11 })
    done.current = true
  }, [map, points])
  return null
}

function FlyTo({ target }) {
  const map = useMap()
  useEffect(() => {
    if (target) map.flyTo(target, Math.max(map.getZoom(), 11), { duration: 0.8 })
  }, [map, target])
  return null
}

const ago = (iso) => {
  const h = (Date.now() - new Date(iso)) / 3.6e6
  if (h < 1) return `${Math.max(1, Math.round(h * 60))} min ago`
  if (h < 48) return `${Math.round(h)} h ago`
  return `${Math.round(h / 24)} days ago`
}

function Detail({ v, radius }) {
  const p = v.position
  const toEdge = p ? Math.max(0, p.dist_km - radius) : null
  // straight-line estimate at current speed (1 knot = 1.852 km/h); the ML ETA will replace this
  const hours = p && p.speed > 0.5 && toEdge > 0 ? toEdge / (p.speed * 1.852) : null
  return (
    <div className="map-detail">
      <div className="map-detail-head">
        <h3>{v.vessel_name}</h3>
        <StatusBadge status={v.call_status} />
      </div>
      <p className="muted small">{v.vessel_type} · {v.flag} flag · {v.loa} m · agent {v.agent}</p>
      <dl className="facts">
        <div><dt>IMO / MMSI</dt><dd><code>{v.imo_number}</code> / <code>{v.mmsi}</code></dd></div>
        <div><dt>Port call</dt><dd>#{v.call_id}{v.berth_number ? ` · berth ${v.berth_number}` : ''}</dd></div>
        {p && <div><dt>Last AIS report</dt><dd>{fmtTime(p.ts)} <span className="muted small">({ago(p.ts)})</span></dd></div>}
        {p && <div><dt>Speed · course</dt><dd>{p.speed.toFixed(1)} kn · {p.course}°{p.nav_status === 1 ? ' · at anchor' : ''}</dd></div>}
        {p && <div><dt>Position</dt><dd>{p.in_anchorage ? 'inside the anchorage geofence' : `${toEdge.toFixed(1)} km from the anchorage`}</dd></div>}
        {v.call_status === 'Expected' && <div><dt>Agent ETA</dt><dd>{fmtTime(v.eta)}</dd></div>}
        {v.call_status === 'Expected' && v.predicted_eta && <div><dt>ML predicted ETA</dt><dd>{fmtTime(v.predicted_eta)}</dd></div>}
        {hours !== null && <div><dt>At current speed</dt><dd>≈ {hours < 1 ? `${Math.round(hours * 60)} min` : `${hours.toFixed(1)} h`} to the anchorage <span className="muted small">(straight line)</span></dd></div>}
        {v.ata && <div><dt>Arrived (ATA)</dt><dd>{fmtTime(v.ata)}</dd></div>}
        {v.atb && <div><dt>Berthed (ATB)</dt><dd>{fmtTime(v.atb)}</dd></div>}
      </dl>
    </div>
  )
}

export default function LiveMap() {
  const data = useFetch('/map/vessels')
  const theme = useThemeName()
  const [selected, setSelected] = useState(null)
  const track = useFetch(selected ? `/map/track/${selected}?hours=24` : null)

  const ships = useMemo(() => (data.data?.vessels ?? [])
    .filter((v) => v.position)
    .sort((a, b) => ORDER[a.call_status] - ORDER[b.call_status] || a.position.dist_km - b.position.dist_km), [data.data])
  const anchorage = data.data?.anchorage
  const ring = useMemo(() => anchorage ? anchorage.polygon.coordinates[0].map(([lon, lat]) => [lat, lon]) : [], [anchorage])
  const points = useMemo(() => [...ships.map((v) => [v.position.lat, v.position.lon]), ...ring], [ships, ring])
  const sel = ships.find((v) => v.mmsi === selected)
  const counts = STATUS_ORDER.reduce((o, s) => ({ ...o, [s]: ships.filter((v) => v.call_status === s).length }), {})
  const latest = ships.reduce((m, v) => (v.position.ts > m ? v.position.ts : m), '')

  if (data.error) return <section className="card section"><p className="load-error">Could not load the map: {data.error}</p></section>

  return (
    <div className="map-layout">
      <section className="map-frame card">
        {data.loading ? <p className="muted pad-top">Loading positions…</p> : (
          <MapContainer center={anchorage?.center ?? [13.08, 80.3]} zoom={9} className="map" scrollWheelZoom>
            <TileLayer key={theme} url={TILE_URL} maxZoom={18} className={`map-tiles map-tiles-${theme === 'dark' ? 'dark' : 'light'}`}
                       attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' />
            <FitOnce points={points} />
            {sel && <FlyTo target={[sel.position.lat, sel.position.lon]} />}
            {ring.length > 0 && (
              <Polygon positions={ring} pathOptions={{ className: 'geo-fence' }}>
                <Tooltip sticky>Anchorage geofence · {anchorage.radius_km} km · arrival is recorded when a ship enters it</Tooltip>
              </Polygon>
            )}
            {track.data?.length > 1 && (
              <Polyline positions={track.data.map((t) => [t.lat, t.lon])} pathOptions={{ className: 'ship-track' }} />
            )}
            {ships.map((v) => (
              <Marker key={v.mmsi} position={[v.position.lat, v.position.lon]}
                      icon={shipIcon(v.call_status, v.position.course, v.mmsi === selected)}
                      zIndexOffset={v.mmsi === selected ? 1000 : 0}
                      eventHandlers={{ click: () => setSelected(v.mmsi) }}>
                <Tooltip direction="top" offset={[0, -10]}>
                  <strong>{v.vessel_name}</strong> · {v.call_status}<br />
                  {v.position.speed.toFixed(1)} kn · {v.position.in_anchorage ? 'in anchorage' : `${v.position.dist_km} km out`}
                </Tooltip>
              </Marker>
            ))}
          </MapContainer>
        )}
        <div className="map-legend"><Legend items={['Expected', 'Waiting', 'Berthed']} />
          <span className="legend-item"><span className="fence-swatch" />anchorage geofence</span>
        </div>
      </section>

      <aside className="map-side card">
        <div className="map-counts">
          <div><strong>{counts.Expected ?? 0}</strong><span>at sea</span></div>
          <div><strong>{counts.Waiting ?? 0}</strong><span>at anchor</span></div>
          <div><strong>{counts.Berthed ?? 0}</strong><span>alongside</span></div>
        </div>
        {latest && <p className="muted small map-fresh">Latest AIS report {fmtTime(latest)}</p>}
        {sel ? (
          <>
            <button className="btn-quiet map-back" onClick={() => setSelected(null)}>← All ships</button>
            <Detail v={sel} radius={anchorage.radius_km} />
            <p className="muted small">{track.loading ? 'Loading track…' : track.data?.length > 1 ? `Dashed line: last 24 h of AIS reports (${track.data.length} points).` : ''}</p>
          </>
        ) : (
          <ul className="map-list">
            {ships.map((v) => (
              <li key={v.mmsi}>
                <button className="map-row" onClick={() => setSelected(v.mmsi)}>
                  <span className={`badge-dot s-${v.call_status.toLowerCase()}`} aria-hidden="true" />
                  <span className="map-row-name">{v.vessel_name}</span>
                  <span className="map-row-meta">{v.position.in_anchorage ? (v.call_status === 'Berthed' ? `berth ${v.berth_number ?? '–'}` : 'anchorage') : `${v.position.dist_km} km`}</span>
                </button>
              </li>
            ))}
            {ships.length === 0 && <li className="muted small">No ships with an open port call.</li>}
          </ul>
        )}
      </aside>
    </div>
  )
}
