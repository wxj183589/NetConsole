export function syslogReceivedAtDate(value: string): Date | null {
  if (typeof value !== 'string' || !/^\d{1,19}$/.test(value)) return null
  // Divide before converting to Number to avoid rounding into the next millisecond.
  return new Date(Number(BigInt(value) / 1_000_000n))
}
