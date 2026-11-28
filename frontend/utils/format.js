// Compact money for dense tables: "12g 34s", "56s 7c", "8c". Copper per unit.
export function money(copper) {
  if (copper === null || copper === undefined) return '—'
  const c = Math.round(copper)
  const g = Math.floor(c / 10000), s = Math.floor((c % 10000) / 100), cu = c % 100
  if (g >= 1000) return `${g.toLocaleString()}g`
  if (g > 0) return `${g}g ${String(s).padStart(2, '0')}s`
  if (s > 0) return `${s}s ${String(cu).padStart(2, '0')}c`
  return `${cu}c`
}

export function compact(n) {
  if (n === null || n === undefined) return '—'
  return Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n)
}

export function dayLabel(epochSeconds) {
  return new Date(epochSeconds * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' })
}

export function ago(epochSeconds) {
  if (!epochSeconds) return 'never'
  const h = (Date.now() / 1000 - epochSeconds) / 3600
  if (h < 1) return '<1h ago'
  if (h < 48) return `${Math.floor(h)}h ago`
  return `${Math.floor(h / 24)}d ago`
}
