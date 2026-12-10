// Kelly's portrait: a dark bob with a side-swept fringe, a smile, and a rising price line on
// her shirt, on the blue gradient of the app. The gradient is CSS, not SVG: an SVG gradient
// needs an id, and the avatar shows several times on a page. The favicon (app/icon.svg)
// draws the same portrait.
const HAIR = "#1e293b";
const SKIN = "#fde2cf";
const BLUE = "#2563eb";

export default function KellyAvatar({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={`flex shrink-0 overflow-hidden rounded-[28%] bg-gradient-to-br from-sky-400 to-blue-700 shadow-sm ${className}`}
    >
      <svg viewBox="0 0 64 64" className="h-full w-full">
        {/* The bob, behind the face; the shirt and the neck. */}
        <path d="M11 52C7 34 10 12 32 9C54 12 57 34 53 52Z" fill={HAIR} />
        <path d="M12 64C14 54 22 50 32 50C42 50 50 54 52 64Z" fill="white" />
        <rect x="28" y="44" width="8" height="8" fill="#f8d3bd" />
        {/* The face, then the fringe swept to one side over it. */}
        <ellipse cx="32" cy="32" rx="15" ry="17" fill={SKIN} />
        <path
          d="M16 32C14 19 22 12 33 12C44 12 50 19 48 30C44 22 37 19 30 21C24 23 20 27 16 32Z"
          fill={HAIR}
        />
        {/* Eyes, brows, cheeks and smile. */}
        <circle cx="26" cy="33" r="2.4" fill={HAIR} />
        <circle cx="38" cy="33" r="2.4" fill={HAIR} />
        <path
          d="M23 29Q26 27.6 29 28.8M35 28.8Q38 27.6 41 29"
          fill="none"
          stroke={HAIR}
          strokeWidth="1.3"
          strokeLinecap="round"
        />
        <circle cx="22.5" cy="38.5" r="2.4" fill="#f9a8d4" opacity="0.7" />
        <circle cx="41.5" cy="38.5" r="2.4" fill="#f9a8d4" opacity="0.7" />
        <path
          d="M27.5 40.5Q32 44.5 36.5 40.5"
          fill="none"
          stroke="#be185d"
          strokeWidth="1.8"
          strokeLinecap="round"
        />
        {/* On her shirt, a price line going up. */}
        <polyline
          points="25,60 29,57 32,59 36.6,54.4"
          fill="none"
          stroke={BLUE}
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <polygon points="39.6,51.4 38.3,56.1 34.9,52.7" fill={BLUE} />
      </svg>
    </span>
  );
}
