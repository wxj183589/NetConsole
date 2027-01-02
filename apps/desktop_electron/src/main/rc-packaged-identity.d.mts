export function requireLegacyPackagedStartup(readManifest: () => unknown, denyStartup: () => void): void
export function matchesClosedRcPackagedPair(
  packageManifest: unknown,
  backendDescription: unknown,
  backendExecutableBasename: unknown,
): boolean
