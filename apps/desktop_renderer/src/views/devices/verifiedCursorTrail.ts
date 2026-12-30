// Only commit the requested cursor after validating the scoped response.
// An absent cursor always denotes the first page, including a refresh.
export function verifiedCursorTrail(trail: string[], cursor?: string): string[] {
  if (cursor === undefined) return []
  const index = trail.indexOf(cursor)
  return index < 0 ? [...trail, cursor] : trail.slice(0, index + 1)
}
