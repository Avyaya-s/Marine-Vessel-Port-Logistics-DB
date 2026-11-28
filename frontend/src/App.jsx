import { useEffect, useState } from 'react'
import { NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { ROLE_LABEL, useAuth } from './auth.jsx'
import AgentHome from './pages/AgentHome.jsx'
import Ask from './pages/Ask.jsx'
import ComingSoon from './pages/ComingSoon.jsx'
import Customs from './pages/Customs.jsx'
import CustomsHome from './pages/CustomsHome.jsx'
import Dashboard from './pages/Dashboard.jsx'
import Landing from './pages/Landing.jsx'
import Login from './pages/Login.jsx'
import OpsHome from './pages/OpsHome.jsx'
import PortCalls from './pages/PortCalls.jsx'
import Upload from './pages/Upload.jsx'
import { useFetch } from './useFetch.js'
import { IconAsk, IconHome, IconMoon, IconRadar, IconRefresh, IconShip, IconStamp, IconSun, IconUpload, Mark } from './icons.jsx'

const NAV = [
  { group: 'Operations', items: [
    { to: '/dashboard',  label: 'Home',       icon: <IconHome /> },
    { to: '/port-calls', label: 'Port Calls', icon: <IconShip /> },
  ]},
  { group: 'Customs', items: [
    { to: '/customs',    label: 'Pending Customs', icon: <IconStamp /> },
  ]},
  { group: 'Assistant', items: [
    { to: '/ask',    label: 'Ask the Database', icon: <IconAsk /> },
    { to: '/upload', label: 'Upload B/L',       icon: <IconUpload /> },
  ]},
  { group: 'Coming soon', items: [
    { to: '/map',    label: 'Live Map', icon: <IconRadar />, soon: true },
  ]},
]
const TITLES = Object.fromEntries(NAV.flatMap((g) => g.items.map((i) => [i.to, i.label])))

// Each stakeholder gets a home screen built for its own job, all reading the
// same database through its own view (external schema).
const HOME = {
  admin:      { title: 'Port Overview', page: <Dashboard />, source: 'v_waiting_time · v_berth_occupancy',
                desc: 'How the port is doing: ships in port, berth use, anchorage waits and the customs risk queue.' },
  operations: { title: 'Berth Planning', page: <OpsHome />, source: 'v_berth_queue',
                desc: 'Ships not yet alongside, in the order they will be ready. Book each one a berth.' },
  customs:    { title: 'Customs Workbench', page: <CustomsHome />, source: 'v_customs_workload',
                desc: 'Uncleared filings, riskiest first. Record inspections, hold or clear.' },
  agent:      { title: 'My Vessels', page: <AgentHome />, source: 'v_agent_calls',
                desc: 'Your company’s ships: where each one is, and whether its paperwork is done.' },
}

// one line under each page title: what the page is for, and what it reads
const PAGE_INFO = {
  '/port-calls': { source: 'port_call ⋈ vessel ⋈ company', desc: 'Every visit to the port, with its vessel, agent, berth and status.' },
  '/customs':    { source: 'v_pending_customs', desc: 'Filings not yet cleared, riskiest first. Clearing is one all-or-nothing transaction.' },
  '/ask':        { source: 'role nl_assistant · read-only', desc: 'Ask in plain English. A local model writes the SQL, and it runs read-only.' },
  '/upload':     { source: 'shipment · container', desc: 'Read a Bill of Lading PDF, check the extracted fields, then save it in one transaction.' },
  '/map':        { source: 'MongoDB ship_location', desc: 'Live AIS positions, joined to vessels by MMSI.' },
}

// light by default; the choice is remembered in this browser only
function useTheme() {
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem('theme') || 'light' } catch { return 'light' }
  })
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try { localStorage.setItem('theme', theme) } catch { /* storage blocked: ignore */ }
  }, [theme])
  return [theme, () => setTheme(theme === 'light' ? 'dark' : 'light')]
}

const initials = (name) => name.split(/\s+/).slice(0, 2).map((w) => w[0]).join('').toUpperCase()

function SidebarProfile() {
  const { user, can } = useAuth()
  const calls = useFetch('/port-calls')
  const berths = useFetch('/berths')
  const customs = useFetch(can('seeCustoms') ? '/customs/pending' : null)
  const vessels = new Set((calls.data ?? []).map((c) => c.vessel_name)).size
  return (
    <div className="profile">
      <div className="avatar" aria-hidden="true">{initials(user.name)}</div>
      <div className="profile-name">{user.name}</div>
      <div className="profile-role">{ROLE_LABEL[user.role]}</div>
      <div className="profile-stats">
        <div><strong>{vessels}</strong><span>Vessels</span></div>
        <div><strong>{berths.data?.length ?? '–'}</strong><span>Berths</span></div>
        {can('seeCustoms')
          ? <div><strong>{customs.data?.length ?? '–'}</strong><span>Pending</span></div>
          : <div><strong>{calls.data?.length ?? '–'}</strong><span>My calls</span></div>}
      </div>
    </div>
  )
}

// a page this role may not open sends it back to the dashboard
function Guard({ path, children }) {
  const { canSee } = useAuth()
  return canSee(path) ? children : <Navigate to="/dashboard" replace />
}

export default function App() {
  const { user } = useAuth()
  const [theme, toggleTheme] = useTheme()
  if (!user) return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path="/login" element={<Login />} />
      {/* any other address (a deep link, or a logout) goes to the login form */}
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  )
  return <Shell theme={theme} toggleTheme={toggleTheme} />
}

function Shell({ theme, toggleTheme }) {
  const { user, logout, canSee } = useAuth()
  const [refreshKey, setRefreshKey] = useState(0)
  const [updated, setUpdated] = useState(new Date())
  const health = useFetch('/health')
  const { pathname } = useLocation()
  const home = HOME[user.role]
  const title = pathname === '/dashboard' ? home.title : TITLES[pathname] ?? home.title
  const info = PAGE_INFO[pathname] ?? home

  function refresh() {
    setRefreshKey((k) => k + 1)   // remounts the page, which re-fetches its data
    setUpdated(new Date())
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-brand"><Mark /> <span>Port Logistics</span></div>
        <div className="topbar-right">
          <span className={`api-status ${health.error ? 'down' : 'up'}`}>
            <span className="api-dot" />{health.error ? 'API offline' : health.loading ? 'Connecting…' : 'API connected'}
          </span>
          <button className="icon-btn" onClick={toggleTheme} aria-label="Toggle dark mode" title="Toggle dark mode">
            {theme === 'light' ? <IconMoon /> : <IconSun />}
          </button>
          <span className="user-chip" title={ROLE_LABEL[user.role]}>
            <span className="user-avatar" aria-hidden="true">{initials(user.name)}</span>{user.username}
          </span>
          <button className="btn-outline" onClick={logout}>Log out</button>
        </div>
      </header>

      <div className="body">
        <aside className="sidebar">
          <SidebarProfile key={refreshKey} />
          <nav>
            {NAV.map((g) => ({ ...g, items: g.items.filter((n) => canSee(n.to)) }))
              .filter((g) => g.items.length > 0)
              .map((g) => (
              <div key={g.group} className="nav-group">
                <div className="nav-heading">{g.group}</div>
                {g.items.map((n) => (
                  <NavLink key={n.to} to={n.to} className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}>
                    <span className="nav-icon" aria-hidden="true">{n.icon}</span>
                    <span className="nav-text">{n.label}</span>
                    {n.soon && <span className="soon">soon</span>}
                  </NavLink>
                ))}
              </div>
            ))}
          </nav>
          <div className="sidebar-foot">PostgreSQL · FastAPI · React</div>
        </aside>

        <main className="content">
          <div className="page-head">
            <div>
              <h1>{title}</h1>
              <p className="page-desc">{info.desc}</p>
            </div>
            <div className="page-actions">
              <span className="source-tag" title="Where this page's data comes from">{info.source}</span>
              <button className="btn-quiet" onClick={refresh} title="Reload the data">
                <IconRefresh /> {updated.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}
              </button>
            </div>
          </div>

          <div className="page" key={refreshKey}>
            <Routes>
              <Route path="/" element={<Navigate to="/dashboard" replace />} />
              <Route path="/dashboard" element={HOME[user.role].page} />
              <Route path="/port-calls" element={<PortCalls />} />
              <Route path="/customs" element={<Guard path="/customs"><Customs /></Guard>} />
              <Route path="/map" element={
                <ComingSoon title="Live vessel map" phase="Phase 3-4 · MongoDB">
                  Latest AIS position of every ship on a Leaflet map, from the MongoDB ship_location
                  time-series collection, joined with vessel names from PostgreSQL by MMSI. Arrival at the
                  anchorage (a $geoWithin geofence) will set the port call's ATA automatically.
                </ComingSoon>} />
              <Route path="/upload" element={<Guard path="/upload"><Upload /></Guard>} />
              <Route path="/ask" element={<Guard path="/ask"><Ask /></Guard>} />
              <Route path="*" element={<Navigate to="/dashboard" replace />} />
            </Routes>
          </div>
        </main>
      </div>
    </div>
  )
}
