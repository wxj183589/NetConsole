export type BlockedStaticProductReason =
  | 'packaged-runtime-unavailable'
  | 'invalid-startup-selection'
  | 'integer-test-unavailable'
  | 'platform-unavailable'

export function dispatchStaticProductEntry<T>(options: {
  argv: readonly string[]
  packaged: boolean
  platform: NodeJS.Platform
  catalog: () => T
  blocked: (reason: BlockedStaticProductReason) => T
}): T
