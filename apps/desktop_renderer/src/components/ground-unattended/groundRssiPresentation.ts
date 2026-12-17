export function displayRssiMagnitude(value: unknown): number | null {
  const numeric = typeof value === 'number'
    ? value
    : typeof value === 'string' && value.trim()
      ? Number(value)
      : Number.NaN
  return Number.isFinite(numeric) ? Math.abs(numeric) : null
}

export function formatDisplayRssi(value: unknown): string {
  const numeric = displayRssiMagnitude(value)
  return numeric == null ? '无记录' : String(numeric)
}
