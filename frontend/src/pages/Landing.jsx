// Public page shown before login: what the system is, who uses it, what is inside.
import { Link } from 'react-router-dom'
import { IconArrow, Mark } from '../icons.jsx'

// The life of one port call. The status is never typed in: the
// set_call_status trigger derives it from these recorded times.
const VOYAGE = [
  { status: 'Expected', field: 'eta', text: 'The agent announces the call. The ETA model refines it as predicted_eta.' },
  { status: 'Waiting',  field: 'ata', text: 'The ship enters the anchorage geofence and its arrival is recorded.' },
  { status: 'Berthed',  field: 'atb', text: 'It moves alongside the berth that allocate_berth() booked for it.' },
  { status: 'Departed', field: 'atd', text: 'It sails. Waiting time (atb − ata) is computed in a view, never stored.' },
]

const DESKS = [
  { who: 'Port operations', does: 'Books berths. allocate_berth() finds the earliest free berth that fits the ship’s length, draft and cargo.', view: 'v_berth_queue' },
  { who: 'Customs',         does: 'Inspects and clears cargo, riskiest filings first. Clearing is one all-or-nothing transaction.', view: 'v_customs_workload' },
  { who: 'Shipping agent',  does: 'Follows its own company’s ships and paperwork, and no one else’s.', view: 'v_agent_calls' },
  { who: 'Harbour master',  does: 'Watches the whole port: occupancy, anchorage waits, ETA accuracy.', view: 'v_waiting_time' },
]

const COUNTS = [['10', 'tables'], ['5', 'triggers'], ['3', 'procedures'], ['6', 'views'], ['104', 'SQL tests']]

const PARTS = [
  { name: 'Relational core', tech: 'PostgreSQL', state: 'built',
    text: 'Vessels, berths, port calls, manifests, shipments, containers, customs filings and inspections. Normalised to BCNF/3NF, with rules enforced by constraints and triggers.' },
  { name: 'Language', tech: 'Local LLM · qwen2.5:7b', state: 'built',
    text: 'Plain-English questions become SQL that runs under a read-only role. Bill of Lading PDFs become reviewed records with a suggested HS code.' },
  { name: 'Live traffic', tech: 'MongoDB time-series', state: 'in progress',
    text: 'AIS positions and marine weather, joined to vessels by MMSI. A geofence query records each arrival automatically.' },
  { name: 'Prediction', tech: 'scikit-learn · XGBoost', state: 'in progress',
    text: 'Arrival-time prediction and customs risk scoring, written back to the port call and the filing.' },
]

// A ship seen from above, bow pointing along +x before rotation.
function Ship({ x, y, rot = 0, len = 52, w = 13, status }) {
  return (
    <g transform={`translate(${x} ${y}) rotate(${rot})`} className="sk-ship" style={{ '--c': `var(--s-${status})` }}>
      <path d={`M${-len / 2} ${-w / 2} h${len - 12} l12 ${w / 2} l-12 ${w / 2} h${-(len - 12)} z`} />
    </g>
  )
}

// Schematic plan of the port: one ship in each status, the anchorage
// geofence, and the five berths along the quay.
function PortSketch() {
  const berths = [['B01', 'Container'], ['B02', 'Container'], ['B03', 'Bulk'], ['B04', 'Tanker'], ['B05', 'General']]
  return (
    <svg className="sketch" viewBox="0 0 440 440" role="img"
         aria-label="Plan of the port: a ship expected offshore, two waiting inside the anchorage geofence, two berthed at the quay, one departing.">
      {/* north arrow */}
      <g className="sk-faint" transform="translate(30 34)">
        <path d="M0 14 L0 -10 M-4 -4 L0 -10 L4 -4" fill="none" />
        <text y="28" textAnchor="middle" className="sk-label">N</text>
      </g>

      {/* tracks */}
      <path className="sk-track" d="M438 34 Q 390 50 344 72" />
      <path className="sk-track" d="M296 92 Q 250 118 214 150" />
      <path className="sk-track" d="M176 232 Q 200 280 214 318" />
      <path className="sk-track" d="M380 318 Q 384 270 392 226" />

      {/* anchorage geofence */}
      <circle cx="150" cy="170" r="64" className="sk-fence" />
      <text x="150" y="94" textAnchor="middle" className="sk-label sk-faint">ANCHORAGE · GEOFENCE</text>

      <Ship x={320} y={82} rot={155} status="expected" />
      <Ship x={130} y={152} rot={20} len={44} w={12} status="waiting" />
      <Ship x={172} y={192} rot={-12} len={44} w={12} status="waiting" />
      <Ship x={60} y={321} len={64} w={15} status="berthed" />
      <Ship x={220} y={321} len={60} w={15} status="berthed" />
      <Ship x={396} y={196} rot={-72} len={50} status="departed" />

      <text x="330" y="54" textAnchor="middle" className="sk-label" style={{ fill: 'color-mix(in srgb, var(--s-expected) 72%, var(--text))' }}>EXPECTED · eta</text>
      <text x="150" y="256" textAnchor="middle" className="sk-label" style={{ fill: 'color-mix(in srgb, var(--s-waiting) 72%, var(--text))' }}>WAITING · ata</text>
      <text x="140" y="296" textAnchor="middle" className="sk-label" style={{ fill: 'color-mix(in srgb, var(--s-berthed) 72%, var(--text))' }}>BERTHED · atb</text>
      <text x="380" y="150" textAnchor="middle" className="sk-label" style={{ fill: 'color-mix(in srgb, var(--s-departed) 72%, var(--text))' }}>DEPARTED · atd</text>

      {/* quay and berths */}
      <defs>
        <linearGradient id="sk-land-fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--grid)" stopOpacity="1" />
          <stop offset="1" stopColor="var(--grid)" stopOpacity="0" />
        </linearGradient>
      </defs>
      <rect x="0" y="336" width="440" height="104" fill="url(#sk-land-fade)" />
      <line x1="0" y1="336" x2="440" y2="336" className="sk-quay" />
      {berths.map(([b, cargo], i) => (
        <g key={b} transform={`translate(${22 + i * 80} 336)`}>
          <line x1="0" y1="-5" x2="0" y2="5" className="sk-quay" />
          {i === 4 && <line x1="76" y1="-5" x2="76" y2="5" className="sk-quay" />}
          <text x="38" y="22" textAnchor="middle" className="sk-label">{b}</text>
          <text x="38" y="36" textAnchor="middle" className="sk-label sk-faint">{cargo}</text>
        </g>
      ))}
    </svg>
  )
}

export default function Landing() {
  return (
    <div className="landing">
      <header className="l-top">
        <div className="wordmark"><Mark /> <span>Port Logistics</span></div>
        <Link to="/login" className="l-signin">Sign in <IconArrow /></Link>
      </header>

      <section className="l-hero">
        <div className="l-hero-text">
        <p className="eyebrow">Marine Vessel Traffic &amp; Port Logistics Tracking System</p>
        <h1>Every ship that calls at the port, from its first ETA to customs clearance, in <em>one</em> database.</h1>
        <p className="l-lede">
          Agents announce arrivals, operations books berths, customs clears the cargo. Each works through
          its own view of the same schema, so a fact recorded once, such as the time a ship arrived,
          is seen by everyone at the same moment.
        </p>
        <div className="l-actions">
          <Link to="/login" className="l-btn">Open the system <IconArrow /></Link>
          <a href="#voyage" className="l-link">How a port call moves</a>
        </div>
        </div>
        <PortSketch />
      </section>

      <section className="l-section" id="voyage">
        <h2 className="l-h2">The life of a port call</h2>
        <ol className="voyage">
          {VOYAGE.map((v, i) => (
            <li key={v.status} className={`voy voy-${v.status.toLowerCase()}`}>
              <span className="voy-mark" aria-hidden="true" />
              <span className="voy-step">0{i + 1}</span>
              <h3>{v.status}</h3>
              <code className="voy-field">{v.field}</code>
              <p>{v.text}</p>
            </li>
          ))}
        </ol>
        <p className="l-note">Nobody types the status. The <code>set_call_status</code> trigger reads the recorded times and sets it.</p>
      </section>

      <section className="l-section">
        <h2 className="l-h2">Four desks, one schema</h2>
        <div className="desks">
          {DESKS.map((d) => (
            <div key={d.who} className="desk">
              <h3>{d.who}</h3>
              <p>{d.does}</p>
              <code>{d.view}</code>
            </div>
          ))}
        </div>
      </section>

      <section className="l-section">
        <h2 className="l-h2">Under the hood</h2>
        <dl className="counts">
          {COUNTS.map(([n, label]) => <div key={label}><dt>{label}</dt><dd>{n}</dd></div>)}
        </dl>
        <div className="parts">
          {PARTS.map((p) => (
            <div key={p.name} className="part">
              <div className="part-head">
                <h3>{p.name}</h3>
                <span className={`part-state ${p.state === 'built' ? 'is-built' : ''}`}>{p.state}</span>
              </div>
              <span className="part-tech">{p.tech}</span>
              <p>{p.text}</p>
            </div>
          ))}
        </div>
      </section>

      <footer className="l-foot">
        <span>DBMS Lab project · CD252IA · Dept. of CSE, RVCE</span>
        <span>Avyaya S Yekkar · Bhuvan K K</span>
      </footer>
    </div>
  )
}
