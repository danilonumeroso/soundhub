import type { ReactNode } from 'react'

// Small stroke/fill icon set; every icon is decorative, buttons carry their own aria-label.
function Svg({ size = 20, fill = false, children }: { size?: number; fill?: boolean; children: ReactNode }) {
  return <svg aria-hidden="true" focusable="false" width={size} height={size} viewBox="0 0 24 24" fill={fill ? 'currentColor' : 'none'} stroke={fill ? 'none' : 'currentColor'} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">{children}</svg>
}

export const HomeIcon = () => <Svg size={22}><path d="M3 11l9-8 9 8" /><path d="M5 10v10h14V10" /></Svg>
export const LibraryIcon = () => <Svg size={22}><path d="M4 4v16" /><path d="M9 4v16" /><path d="M14 5l6 14" /></Svg>
export const ScenesIcon = () => <Svg size={22}><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></Svg>
export const SoundboardIcon = () => <Svg size={22}><path d="M4 10v4" /><path d="M8 6v12" /><path d="M12 3v18" /><path d="M16 7v10" /><path d="M20 10v4" /></Svg>
export const ReceiversIcon = () => <Svg size={22}><rect x="6" y="3" width="12" height="18" rx="2.5" /><circle cx="12" cy="14" r="3" /><path d="M12 7h.01" /></Svg>
export const PlusIcon = () => <Svg><path d="M12 5v14M5 12h14" /></Svg>
export const PlayIcon = ({ size = 22 }: { size?: number }) => <Svg size={size} fill><path d="M7 4.5v15L19.5 12z" /></Svg>
export const PauseIcon = ({ size = 22 }: { size?: number }) => <Svg size={size} fill><rect x="5.5" y="4" width="4.5" height="16" rx="1" /><rect x="14" y="4" width="4.5" height="16" rx="1" /></Svg>
export const PrevIcon = () => <Svg size={22} fill><path d="M6 5h2.5v14H6zM20 5v14L9.5 12z" /></Svg>
export const NextIcon = () => <Svg size={22} fill><path d="M18 5h-2.5v14H18zM4 5v14l10.5-7z" /></Svg>
export const StopIcon = () => <Svg size={20} fill><rect x="5" y="5" width="14" height="14" rx="2" /></Svg>
export const ShuffleIcon = () => <Svg><path d="M16 3h5v5" /><path d="M4 20L21 3" /><path d="M21 16v5h-5" /><path d="M15 15l6 6" /><path d="M4 4l5 5" /></Svg>
export const RepeatIcon = () => <Svg><path d="M17 2l4 4-4 4" /><path d="M3 11V9a3 3 0 0 1 3-3h15" /><path d="M7 22l-4-4 4-4" /><path d="M21 13v2a3 3 0 0 1-3 3H3" /></Svg>
export const VolumeIcon = () => <Svg><path d="M11 5L6 9H3v6h3l5 4V5z" /><path d="M15.5 8.5a5 5 0 0 1 0 7" /></Svg>
export const MutedIcon = () => <Svg><path d="M11 5L6 9H3v6h3l5 4V5z" /><path d="M16 9l5 6M21 9l-5 6" /></Svg>
export const MusicIcon = () => <Svg size={24}><path d="M9 18V5l11-2v13" /><circle cx="6" cy="18" r="3" /><circle cx="17" cy="16" r="3" /></Svg>

// Deterministic cover colours derived from an id, so each file keeps the same artwork.
export function coverStyle(seed: string): { background: string } {
  let hash = 0
  for (let index = 0; index < seed.length; index += 1) hash = (hash * 31 + seed.charCodeAt(index)) >>> 0
  const hue = hash % 360
  return { background: `linear-gradient(135deg, hsl(${hue} 70% 58%), hsl(${(hue + 40) % 360} 60% 22%))` }
}
export function tileHue(seed: string): number {
  let hash = 7
  for (let index = 0; index < seed.length; index += 1) hash = (hash * 33 + seed.charCodeAt(index)) >>> 0
  return hash % 360
}
export const ChevronUpIcon = () => <Svg size={22}><path d="M6 15l6-6 6 6" /></Svg>
export const ChevronDownIcon = () => <Svg size={24}><path d="M6 9l6 6 6-6" /></Svg>
