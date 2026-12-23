import { win32 } from 'node:path'

/** Window-owned native chooser, not a renderer or public path interface. */
export async function runStaticCatalogExport({ owned, isCurrent, choose }) {
  const { exportDirectory, exportStaticSnapshot } = owned
  if (!exportDirectory || !exportStaticSnapshot || !isCurrent()) return 'unavailable'
  const suggested = win32.join(exportDirectory, `NetConsole-V2-Static-${owned.siteId}.json`)
  const result = await choose(suggested)
  if (result.canceled || !result.filePath) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  if (!win32.isAbsolute(result.filePath)
      || win32.normalize(win32.dirname(result.filePath)).toLowerCase()
      !== win32.normalize(exportDirectory).toLowerCase()) return 'outside'
  return exportStaticSnapshot(win32.basename(result.filePath))
}

/** The trusted Main dialog is the only source of a fully selected Static path. */
export async function runSelectedStaticExport({ owned, isCurrent, choose, confirm }) {
  if (!owned.exportSelectedStatic || !isCurrent()) return 'unavailable'
  const result = await choose(`NetConsole-V2-Static-${owned.siteId}.json`)
  if (result.canceled || !result.filePath) return 'cancelled'
  if (!win32.isAbsolute(result.filePath) || !/^[A-Za-z]:\\/.test(result.filePath)
      || win32.normalize(result.filePath) !== result.filePath || result.filePath.includes('\0')
      || !/^[A-Za-z0-9_-][A-Za-z0-9_ -]{0,95}\.json$/.test(win32.basename(result.filePath))) return 'outside'
  if (!isCurrent()) return 'unavailable'
  if (!await confirm(result.filePath)) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  return owned.exportSelectedStatic(result.filePath)
}
