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
