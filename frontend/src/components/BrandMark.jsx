export default function BrandMark({ size = 34 }) {
  return (
    <span className="brand-mark brand-svg-mark" style={{ width: size, height: size }} aria-hidden="true">
      <svg viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <linearGradient id="dm-bg" x1="6" y1="6" x2="58" y2="58" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#8B5CF6" />
            <stop offset="55%" stopColor="#6366F1" />
            <stop offset="100%" stopColor="#0EA5E9" />
          </linearGradient>
          <linearGradient id="dm-spark" x1="20" y1="16" x2="44" y2="48" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#FFFFFF" />
            <stop offset="100%" stopColor="#E0F2FE" />
          </linearGradient>
        </defs>
        <rect x="2" y="2" width="60" height="60" rx="16" fill="url(#dm-bg)" />
        <path
          d="M32 10L50 18V33C50 44 42.2 51.8 32 55C21.8 51.8 14 44 14 33V18L32 10Z"
          fill="#0F172A"
          fillOpacity="0.26"
          stroke="rgba(255,255,255,0.42)"
          strokeWidth="2"
        />
        <path
          d="M25 26L18.5 32L25 38M39 26L45.5 32L39 38M34.5 23L29.5 41"
          stroke="url(#dm-spark)"
          strokeWidth="3.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="48" cy="16" r="4" fill="#34D399" stroke="#FFFFFF" strokeWidth="1.6" />
      </svg>
    </span>
  )
}
