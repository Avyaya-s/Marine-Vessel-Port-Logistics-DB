# frontend/

React + Vite web app. It talks only to the FastAPI backend (`/api/...`), never to PostgreSQL directly.

## Run

The backend must be running first (see `backend/README.md`). Then, from the `frontend` folder:

```powershell
npm install        # once, or after package.json changes
npm run dev
```

Open http://localhost:5173. It opens on a public page that describes the project (no login needed); **Open the system** leads to the login. Vite forwards every `/api/...` request to the backend on port 8000 (see `vite.config.js`).

## Login

The app starts at a login page (demo accounts listed on it; see `backend/README.md`). The token is kept in `sessionStorage` (gone when the tab closes) and sent with every request; a 401 logs you out. Pages and buttons a role can't use are hidden, but **the backend is what enforces the rules**: hiding a button is only convenience.

## Pages

| Page | Shows | Database objects behind it |
|---|---|---|
| About (`/`, public) | what the system is: the life of a port call, the four stakeholders and their views, what is built and what is in progress | none (static) |
| Home (per role) | **admin**: Port Overview (calls per status, berth schedule, waiting times, risk). **operations**: Berth Planning (queue + Gantt). **customs**: Customs Workbench (inbox + filing detail + record inspection / clear). **agent**: My Vessels (progress tracker per ship). See `docs/stakeholder_views.md` | `v_berth_queue`, `v_customs_workload`, `v_agent_calls`, ... |
| Port Calls | every visit, filtered by status (Active by default: Expected + Waiting + Berthed; or one status, Departed, All) with counts, plus a search by vessel, call no., agent or berth; the filter is kept in the URL (`?status=waiting&q=godavari`). **Allocate berth** button for calls with no berth | `allocate_berth()` |
| Customs | uncleared filings, riskiest first; **Clear** with a duty amount | `v_pending_customs`, `clear_customs()` |
| Ask the Database | plain-English question -> generated SQL + results | `/api/ask` (local LLM, read-only `nl_assistant`) |
| Upload B/L | upload a Bill of Lading PDF, review the extracted fields and HS suggestion, confirm to insert. `/upload?sample=<file>` runs a sample directly (demo link) | `/api/documents/*` |
| Live Map | Leaflet map of every ship with an open port call at its latest AIS position, coloured by status, with the anchorage geofence; click a ship for details and its last 24 h track. Agents see only their own ships | `/api/map/*` (MongoDB `ship_location` + PostgreSQL, joined by MMSI) |

Every page has a one-line description under its title and a dashed tag naming the view or table it reads (for example `v_berth_queue`).

When the database rejects an action (trigger, CHECK or procedure error), the page shows the database's own message in a red banner.

## Files

| File | Contents |
|---|---|
| `src/App.jsx` | layout, sidebar, routes |
| `src/api.js` | `get` / `post` helpers; adds the login token; turns API errors into readable messages |
| `src/auth.jsx` | login state, `login` / `logout`, which role may see which page or button |
| `src/pages/Landing.jsx` | public About page shown before login, with the port plan drawing |
| `src/pages/Login.jsx` | login page |
| `src/icons.jsx` | brand mark and line icons (inline SVG) |
| `src/pages/LiveMap.jsx` | live map (Leaflet + react-leaflet). Base map: OpenStreetMap tiles, needs internet; ships and geofence still draw without it |
| `src/useFetch.js` | load data when a page opens, `reload()` after a change |
| `src/format.js` | times in IST, durations, INR amounts |
| `src/components.jsx` | status and risk badges, notices, sections |
| `src/charts.jsx` | berth timeline, segmented bar, ranked bars, meter list, tooltips (plain HTML/CSS, no chart library) |
| `src/pages/` | one file per page |
| `src/styles.css` | all styling; light and dark theme via CSS variables. Fonts: Newsreader (headings), IBM Plex Sans (text), IBM Plex Mono (codes, SQL names), self-hosted through `@fontsource` so the demo works offline |
