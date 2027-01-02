import { win32 } from 'node:path'

/** Native Main-only AP workbook chooser. No renderer path or download authority. */
export async function runTracksideApExcelExport({ owned, isCurrent, choose }) {
  const { exportDirectory, exportTracksideApWorkbook } = owned
  if (!exportDirectory || !exportTracksideApWorkbook || !isCurrent()) return 'unavailable'
  const suggested = win32.join(exportDirectory, `NetConsole-V2-Trackside-AP-${owned.siteId}.xlsx`)
  const result = await choose(suggested)
  if (result.canceled || !result.filePath) return 'cancelled'
  if (!isCurrent()) return 'unavailable'
  if (!win32.isAbsolute(result.filePath)
      || win32.normalize(win32.dirname(result.filePath)).toLowerCase()
      !== win32.normalize(exportDirectory).toLowerCase()) return 'outside'
  return exportTracksideApWorkbook(win32.basename(result.filePath))
}
