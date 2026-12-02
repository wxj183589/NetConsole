export const deviceLayoutKey = 'device-management.layout:v1' as const

export const deviceDensityOptions = [
  { value: 'compact', label: '紧凑密度' },
  { value: 'standard', label: '标准密度' },
  { value: 'comfortable', label: '宽松密度' },
] as const

export const devicePaneLimits = {
  group: { min: 176, max: 288 },
  context: { min: 300, max: 440 },
}

type DeviceDensity = typeof deviceDensityOptions[number]['value']

interface DeviceLayout {
  groupWidth: number | null
  contextWidth: number | null
  density: DeviceDensity
}

function readWidth(value: unknown, { min, max }: { min: number; max: number }): number | null {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.max(min, Math.min(max, Math.round(value)))
    : null
}

export function readDeviceLayout(value: unknown): DeviceLayout {
  const stored = value && typeof value === 'object' ? value as Partial<DeviceLayout> : {}
  return {
    groupWidth: readWidth(stored.groupWidth, devicePaneLimits.group),
    contextWidth: readWidth(stored.contextWidth, devicePaneLimits.context),
    density: deviceDensityOptions.find(option => option.value === stored.density)?.value ?? 'standard',
  }
}
