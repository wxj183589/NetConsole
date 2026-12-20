import identity from '../../build/rc-test-identity.json' with { type: 'json' }

const packageIdentityField = 'netconsoleRcTestIdentity'

export function projectRcPackagedIdentity(kind) {
  if (kind !== 'installed' && kind !== 'portable') {
    throw new TypeError('NETCONSOLE_RC_ARTIFACT_KIND_REQUIRED')
  }
  const artifact = identity[kind]
  return {
    ...artifact,
    buildEnabled: false,
    // This is the metadata contract for a later isolated builder, not a
    // runnable electron-builder configuration or input read from the host.
    packageMetadata: {
      name: artifact.packageName,
      [packageIdentityField]: {
        schemaVersion: identity.schemaVersion,
        flavor: identity.flavor,
        artifactKind: kind,
        appId: artifact.appId,
      },
    },
  }
}

export function legacyPackagedStartupAllowed(packageManifest) {
  if (!packageManifest || typeof packageManifest !== 'object' || Array.isArray(packageManifest)
      || typeof packageManifest.name !== 'string' || !packageManifest.name) {
    return false
  }
  if (Object.hasOwn(packageManifest, packageIdentityField)) {
    // Known or malformed RC metadata must never reach the legacy startup.
    // Paired RC Backend authority and native isolation are not wired yet.
    return false
  }
  return packageManifest.name === identity.legacyPackageName
}

export function requireLegacyPackagedStartup(readManifest, denyStartup) {
  let allowed = false
  try {
    allowed = legacyPackagedStartupAllowed(readManifest())
  } catch {
    // No fallback to legacy settings if the packaged identity is unreadable.
  }
  if (!allowed) {
    denyStartup()
    throw new Error('Packaged startup denied before opening a profile or data root')
  }
}
