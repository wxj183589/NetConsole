const catalogFlag = '--v2-persistent-catalog'
const integerTestFlag = '--v2-integer-runtime'

function matchingFlags(argv, name) {
  return argv.filter(value => value === name || value.startsWith(name + '='))
}

/**
 * Select the Static-only V2 host before importing the old desktop composition.
 * The separately built Static host contains no TEST or legacy entry point.
 */
export function dispatchStaticProductEntry({
  argv, packaged, platform, catalog, blocked,
}) {
  if (packaged) return blocked('packaged-runtime-unavailable')

  const catalogFlags = matchingFlags(argv, catalogFlag)
  const integerFlags = matchingFlags(argv, integerTestFlag)
  if (integerFlags.length) return blocked('integer-test-unavailable')

  if (catalogFlags.length && (
    catalogFlags.length !== 1 || catalogFlags[0] !== catalogFlag || argv.at(-1) !== catalogFlag
  )) return blocked('invalid-startup-selection')
  if (platform !== 'win32') return blocked('platform-unavailable')
  return catalog()
}
