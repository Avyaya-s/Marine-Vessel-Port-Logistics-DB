// Small line icons (inline SVG, drawn with the current text colour).
// Hand-made so the app has no icon-font dependency and works offline.

const Svg = ({ children, size = 18 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
       strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {children}
  </svg>
)

// The brand mark: a berth seen from above, a ship moored alongside it.
export const Mark = ({ size = 26 }) => (
  <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
    <rect x="1" y="1" width="30" height="30" rx="7" fill="var(--ink)" />
    <path d="M7 22.5h18" stroke="var(--signal)" strokeWidth="2.2" strokeLinecap="round" />
    <path d="M9 18.5h11.5l3-3.5H9z" fill="var(--paper)" />
    <path d="M12 15v-3.5h5V15" stroke="var(--paper)" strokeWidth="1.6" fill="none" />
  </svg>
)

export const IconHome = () => <Svg><path d="M4 11.5 12 5l8 6.5" /><path d="M6.5 10v9h11v-9" /><path d="M10 19v-5h4v5" /></Svg>
export const IconShip = () => <Svg><path d="M3 15h18l-2.5 4h-13z" /><path d="M6 15V10h12v5" /><path d="M10 10V6h4v4" /><path d="M2.5 21.5c2 0 2-1 4-1s2 1 4 1 2-1 4-1 2 1 4 1 2-1 3-1" /></Svg>
export const IconStamp = () => <Svg><path d="M9.5 4h5l-1 7h-3z" /><path d="M5 14h14v3H5z" /><path d="M7 20h10" /><path d="M10.5 11v3m3-3v3" /></Svg>
export const IconAsk = () => <Svg><ellipse cx="12" cy="6" rx="7" ry="2.5" /><path d="M5 6v12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5V6" /><path d="M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5" /></Svg>
export const IconUpload = () => <Svg><path d="M14 3H7a1.5 1.5 0 0 0-1.5 1.5v15A1.5 1.5 0 0 0 7 21h10a1.5 1.5 0 0 0 1.5-1.5V7.5z" /><path d="M14 3v4.5h4.5" /><path d="M12 17.5v-6m-2.5 2.5L12 11.5l2.5 2.5" /></Svg>
export const IconRadar = () => <Svg><circle cx="12" cy="12" r="8.5" /><circle cx="12" cy="12" r="4.5" /><path d="M12 12 18 6" /><circle cx="15.5" cy="15" r="1" fill="currentColor" stroke="none" /></Svg>
export const IconMoon = () => <Svg size={16}><path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5z" /></Svg>
export const IconSun = () => <Svg size={16}><circle cx="12" cy="12" r="4" /><path d="M12 2.5v2m0 15v2m9.5-9.5h-2m-15 0h-2m15.2-6.7-1.4 1.4M6.7 17.3l-1.4 1.4m0-13.4 1.4 1.4m10.6 10.6 1.4 1.4" /></Svg>
export const IconRefresh = () => <Svg size={15}><path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3" /><path d="M19.5 4.5v4h-4" /></Svg>
export const IconArrow = () => <Svg size={16}><path d="M5 12h14m-5-5 5 5-5 5" /></Svg>
