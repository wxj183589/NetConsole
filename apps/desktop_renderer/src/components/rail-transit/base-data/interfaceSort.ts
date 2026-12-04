const aliases: Record<string, string> = {
  ge: 'gigabitethernet', gei: 'gigabitethernet', gigabitethernet: 'gigabitethernet',
  xge: 'ten-gigabitethernet', xgigabitethernet: 'ten-gigabitethernet',
  tengigabitethernet: 'ten-gigabitethernet', 'ten-gigabitethernet': 'ten-gigabitethernet',
}
const order: Record<string, number> = { ethernet: 90, gigabitethernet: 100, 'ten-gigabitethernet': 110 }

export function interfaceSortKey(value: string): [number, number, string, number[], string] {
  const text = String(value || '').trim().toLocaleLowerCase()
  if (!text) return [2, 0, '', [], '']
  const match = text.match(/^([a-z][a-z-]*[a-z])[-_ ]?(\d+(?:[/.:-]\d+)*)$/i)
  if (!match) return [1, 0, '', [], text]
  const prefix = aliases[match[1].replace(/-$/, '')] || match[1]
  return [0, order[prefix] ?? 500, prefix, match[2].split(/[/.:-]/).map(Number), '']
}

export function compareInterfaces(left: string, right: string): number {
  const a = interfaceSortKey(left)
  const b = interfaceSortKey(right)
  for (const index of [0, 1] as const) if (a[index] !== b[index]) return a[index] - b[index]
  const prefix = a[2].localeCompare(b[2])
  if (prefix) return prefix
  const size = Math.max(a[3].length, b[3].length)
  for (let index = 0; index < size; index += 1) {
    const delta = (a[3][index] ?? -1) - (b[3][index] ?? -1)
    if (delta) return delta
  }
  return a[4].localeCompare(b[4], undefined, { numeric: true })
}
