import type { RailDesignPoint } from '../api/railApDesign'
import type { Mileage } from '../types/railTransitBaseData'

interface ChainageOptions {
  prefix?: string
  sourceText?: string
  side?: RailDesignPoint['side']
}

function sourceParts(value = '') {
  const text = value.normalize('NFKC').replace(/\s+/g, '').toUpperCase()
  return /^([A-Z]*K)?(-?)(\d+)\+(\d{1,3}(?:\.\d+)?)$/.exec(text)
}

function qualifiedPrefix(value?: string): string {
  const prefix = value?.trim().toUpperCase() || ''
  return /^[A-Z]+DK$/.test(prefix) || prefix === 'DK' ? prefix : ''
}

export function formatRailChainage(meters: number | null | undefined, options: ChainageOptions = {}): string {
  if (typeof meters !== 'number' || !Number.isFinite(meters)) return ''
  const magnitude = Math.round(Math.abs(meters))
  const prefix = qualifiedPrefix(options.prefix) || qualifiedPrefix(sourceParts(options.sourceText)?.[1]) || (
    options.side === 'left' ? 'ZDK' : options.side === 'right' ? 'YDK' : 'DK'
  )
  const sign = meters < 0 && magnitude > 0 ? '-' : ''
  const kilometers = Math.floor(magnitude / 1000)
  const remainder = String(magnitude % 1000).padStart(3, '0')
  return `${prefix}${sign}${kilometers}+${remainder}`
}

export function formatRailChainageSource(text?: string, meters?: number | null): string {
  const parts = sourceParts(text)
  const numericText = text?.trim()
  const parsed = parts ? (parts[2] ? -1 : 1) * (Number(parts[3]) * 1000 + Number(parts[4]))
    : numericText && /^-?\d+(?:\.\d+)?$/.test(numericText) ? Number(numericText) : undefined
  return formatRailChainage(meters ?? parsed, { sourceText: text })
}

export function formatRailActualChainage(mileage: Mileage | null | undefined): string {
  if (!mileage?.valid) return ''
  const rawPrefix = qualifiedPrefix(sourceParts(mileage.raw)?.[1])
  return formatRailChainage(mileage.meters, {
    prefix: rawPrefix || mileage.line_type, sourceText: mileage.normalized,
  })
}

export function formatRailDesignChainage(point: Pick<RailDesignPoint, 'mileage_m' | 'chainage_prefix' | 'side'>): string {
  return formatRailChainage(point.mileage_m, { prefix: point.chainage_prefix, side: point.side })
}
