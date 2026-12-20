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

function exactOwnFields(value, expected) {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === Object.keys(expected).length
    && Object.entries(expected).every(([key, field]) => Object.hasOwn(value, key) && value[key] === field))
}

// Validate the closed, read-only staging contract. This does not verify a
// binary or filesystem path and must never authorize packaged startup.
export function matchesClosedRcPackagedPair(packageManifest, backendDescription, backendExecutableBasename) {
  if (!packageManifest || typeof packageManifest !== 'object' || Array.isArray(packageManifest)
      || !Object.hasOwn(packageManifest, 'name') || !Object.hasOwn(packageManifest, packageIdentityField)) {
    return false
  }
  const metadata = packageManifest[packageIdentityField]
  const kind = metadata?.artifactKind
  if (kind !== 'installed' && kind !== 'portable') return false
  const artifact = projectRcPackagedIdentity(kind)
  const expectedMetadata = artifact.packageMetadata[packageIdentityField]
  return packageManifest.name === artifact.packageName
    && exactOwnFields(metadata, expectedMetadata)
    && backendExecutableBasename === `${artifact.backendExecutableName}.exe`
    && exactOwnFields(backendDescription, {
      ...expectedMetadata,
      backendExecutableName: artifact.backendExecutableName,
      backendDataNamespace: artifact.backendDataNamespace,
      profileNamespace: artifact.profileNamespace,
      buildEnabled: false,
    })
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
